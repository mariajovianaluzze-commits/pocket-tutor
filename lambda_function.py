"""Pocket Tutor SMS/USSD AWS Lambda handler."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
from typing import Any, Mapping
from urllib.parse import parse_qs


LOGGER = logging.getLogger()
LOGGER.setLevel(os.getenv("LOG_LEVEL", "INFO"))

TABLE_NAME = os.getenv("CACHE_TABLE_NAME", "PocketTutorCache")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
MAX_SMS_CHARS = 155
MAX_USSD_PROMPT_CHARS = 120

SYSTEM_INSTRUCTION = (
    "You are Pocket Tutor, an exam tutor for low-internet SMS/USSD feature phones. "
    "Rules: plain ASCII only (no markdown, emojis, or bullets), SMS <= 155 chars, "
    "USSD prompt <= 120 chars, tolerate typos/slang, match student language, stay on "
    'school subjects. Return ONLY valid JSON: {"intent":"EXPLAIN|QUIZ|FOLLOW_UP|OFF_TOPIC",'
    '"topic_tag":"subject_topic","cacheable":true,"sms_reply":"<=155 chars",'
    '"ussd_menu":{"prompt":"<=120 chars","options":["1. A","2. B","3. C"],'
    '"correct_option":"1","tip":"<=100 chars"}} EXPLAIN: cacheable=true, empty '
    "ussd_menu. QUIZ: 3 options, cacheable=false, include question+options in sms_reply. "
    "FOLLOW_UP/OFF_TOPIC: cacheable=false."
)

# These are deliberately kept at module scope so local_test.py can replace them with
# in-memory doubles without needing AWS credentials or a Gemini API key.
_table: Any = None
_gemini_client: Any = None


def _dynamo_table() -> Any:
    global _table
    if _table is None:
        import boto3

        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def _gemini() -> Any:
    global _gemini_client
    if _gemini_client is None:
        from google import genai

        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        _gemini_client = genai.Client(api_key=api_key)
    return _gemini_client


def _ascii(value: Any) -> str:
    """Return plain ASCII text suitable for a feature-phone response."""
    if value is None:
        return ""
    return str(value).encode("ascii", "ignore").decode("ascii")


def _sms(value: Any) -> str:
    # Keep the requested slicing explicit. Removing non-ASCII characters first
    # prevents a multi-byte character from being sent to an SMS gateway.
    return _ascii(value)[:MAX_SMS_CHARS]


def _ussd_prompt(value: Any) -> str:
    return _ascii(value)[:MAX_USSD_PROMPT_CHARS]


def _decode_body(event: Mapping[str, Any]) -> dict[str, Any]:
    """Decode API Gateway proxy, direct JSON, and Africa's Talking form input."""
    body = event.get("body")
    if body is None:
        data: Any = dict(event)
    else:
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode("utf-8")
        if isinstance(body, Mapping):
            data = dict(body)
        elif isinstance(body, str):
            stripped = body.strip()
            if stripped.startswith("{"):
                data = json.loads(stripped)
            else:
                parsed = parse_qs(body, keep_blank_values=True)
                data = {key: values[-1] if values else "" for key, values in parsed.items()}
        else:
            data = {}

        # Some API Gateway clients put parameters in the query string.
        query = event.get("queryStringParameters") or {}
        for key, value in query.items():
            data.setdefault(key, value)

    if not isinstance(data, dict):
        return {}
    return data


def _channel_and_text(data: Mapping[str, Any]) -> tuple[str, str, str | None]:
    channel_value = str(data.get("channel", "")).lower()
    is_ussd = channel_value == "ussd" or any(
        data.get(name) for name in ("sessionId", "session_id", "serviceCode", "service_code")
    )
    channel = "ussd" if is_ussd else "sms"
    text = data.get("text") or data.get("message") or data.get("query") or ""
    topic_tag = data.get("topic_tag") or data.get("topicTag")
    return channel, _ascii(text).strip(), _ascii(topic_tag).strip() or None


def _lookup_topic_tag(text: str, supplied_topic_tag: str | None) -> str:
    """Build a stable DynamoDB key before Gemini has classified the question.

    The webhook does not normally contain a topic tag. A normalized request key
    therefore makes the cache useful on the next identical request. The model's
    subject topic is stored separately as model_topic_tag for observability.
    """
    if supplied_topic_tag:
        normalized = re.sub(r"[^a-z0-9:_-]+", "_", supplied_topic_tag.lower()).strip("_")
        if normalized:
            return normalized[:500]

    normalized_text = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    if normalized_text:
        if len(normalized_text) <= 450:
            return f"request:{normalized_text}"
    digest = hashlib.sha256(text.lower().encode("utf-8")).hexdigest()
    return f"request:{digest}"


def _cache_get(topic_tag: str) -> dict[str, Any] | None:
    try:
        response = _dynamo_table().get_item(
            Key={"topic_tag": topic_tag}, ConsistentRead=True
        )
        item = response.get("Item")
        if item and item.get("sms_reply"):
            return item
    except Exception:
        LOGGER.exception("DynamoDB cache read failed")
    return None


def _cache_put(topic_tag: str, answer: Mapping[str, Any]) -> None:
    item = {
        "topic_tag": topic_tag,
        "model_topic_tag": answer.get("topic_tag", topic_tag),
        "intent": "EXPLAIN",
        "cacheable": True,
        "sms_reply": _sms(answer.get("sms_reply")),
        "ussd_menu": {},
    }
    try:
        _dynamo_table().put_item(Item=item)
    except Exception:
        # A cache outage should not turn a valid generated answer into a failed SMS.
        LOGGER.exception("DynamoDB cache write failed")


def _parse_model_answer(response: Any) -> dict[str, Any]:
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, dict):
        answer = parsed
    else:
        raw = getattr(response, "text", "") or ""
        answer = json.loads(raw)
    if not isinstance(answer, dict):
        raise ValueError("Gemini response was not a JSON object")
    return answer


def generate_answer(text: str) -> dict[str, Any]:
    """Ask Gemini for one constrained Pocket Tutor response."""
    from google.genai import types

    response = _gemini().models.generate_content(
        model=GEMINI_MODEL,
        contents=(
            "Student message from an SMS or USSD webhook. Answer this message using "
            "the required JSON schema.\nStudent message: " + text
        ),
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    answer = _parse_model_answer(response)

    intent = str(answer.get("intent", "OFF_TOPIC")).upper()
    if intent not in {"EXPLAIN", "QUIZ", "FOLLOW_UP", "OFF_TOPIC"}:
        intent = "OFF_TOPIC"
    answer["intent"] = intent
    answer["topic_tag"] = _ascii(answer.get("topic_tag") or "general")[:200]
    answer["sms_reply"] = _sms(answer.get("sms_reply"))
    answer["cacheable"] = bool(answer.get("cacheable")) and intent == "EXPLAIN"

    menu = answer.get("ussd_menu")
    if not isinstance(menu, dict):
        menu = {}
    if intent == "EXPLAIN":
        answer["ussd_menu"] = {}
    else:
        options = menu.get("options")
        if not isinstance(options, list):
            options = []
        menu["prompt"] = _ussd_prompt(menu.get("prompt"))
        menu["options"] = [_ascii(option)[:40] for option in options[:3]]
        menu["correct_option"] = _ascii(menu.get("correct_option"))[:10]
        menu["tip"] = _ascii(menu.get("tip"))[:100]
        answer["ussd_menu"] = menu

    if not answer["sms_reply"]:
        answer["sms_reply"] = "Sorry, I could not prepare an answer. Please try again."
    return answer


def _render_ussd(answer: Mapping[str, Any]) -> str:
    intent = answer.get("intent", "OFF_TOPIC")
    menu = answer.get("ussd_menu") or {}
    if intent == "QUIZ" and menu.get("prompt"):
        parts = [_ussd_prompt(menu.get("prompt"))]
        options = menu.get("options") or []
        parts.extend(_ascii(option)[:40] for option in options[:3])
        return "CON " + "\n".join(parts)
    return "END " + _ussd_prompt(answer.get("sms_reply"))


def lambda_handler(event: Mapping[str, Any], context: Any) -> dict[str, Any]:
    """Handle Africa's Talking SMS/USSD webhooks through API Gateway."""
    del context
    try:
        data = _decode_body(event)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return _http_response(400, "Invalid webhook payload.")

    channel, text, supplied_topic_tag = _channel_and_text(data)
    if not text:
        message = "Please send a question."
        return _http_response(400, "END " + message if channel == "ussd" else message)

    lookup_tag = _lookup_topic_tag(text, supplied_topic_tag)
    answer = _cache_get(lookup_tag)
    if answer is None:
        try:
            answer = generate_answer(text)
        except Exception:
            LOGGER.exception("Tutor response generation failed")
            return _http_response(500, "Pocket Tutor is unavailable. Please try again.")

        if answer.get("intent") == "EXPLAIN" and answer.get("cacheable") is True:
            _cache_put(lookup_tag, answer)

    body = _render_ussd(answer) if channel == "ussd" else _sms(answer.get("sms_reply"))
    return _http_response(200, body)


def _http_response(status_code: int, body: str) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "text/plain; charset=utf-8"},
        "body": _ascii(body),
    }
