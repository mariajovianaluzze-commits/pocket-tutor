"""Run a dependency-free local demo of the Lambda handler.

Usage: python local_test.py
"""

from __future__ import annotations

import json
import urllib.parse

import lambda_function as app


class FakeTable:
    def __init__(self) -> None:
        self.items: dict[str, dict] = {}
        self.put_count = 0

    def get_item(self, *, Key: dict, ConsistentRead: bool) -> dict:
        assert ConsistentRead is True
        item = self.items.get(Key["topic_tag"])
        return {"Item": item} if item else {}

    def put_item(self, *, Item: dict) -> None:
        self.items[Item["topic_tag"]] = Item
        self.put_count += 1


fake_table = FakeTable()
generated = {"count": 0}
app._table = fake_table


def fake_generate_answer(text: str) -> dict:
    generated["count"] += 1
    return {
        "intent": "EXPLAIN",
        "topic_tag": "math_fractions",
        "cacheable": True,
        "sms_reply": "A fraction shows part of a whole. In 3/4, 3 is the numerator and 4 is the denominator.",
        "ussd_menu": {},
    }


app.generate_answer = fake_generate_answer


def invoke_sms(question: str) -> dict:
    body = urllib.parse.urlencode({"from": "+256700000000", "text": question})
    return app.lambda_handler({"body": body}, None)


first = invoke_sms("What is a fraction?")
second = invoke_sms("What is a fraction?")
assert first["statusCode"] == 200
assert second["statusCode"] == 200
assert first["body"] == second["body"]
assert generated["count"] == 1, "the second request should come from DynamoDB cache"
assert fake_table.put_count == 1
assert len(first["body"]) <= 155

quiz_answer = {
    "intent": "QUIZ",
    "topic_tag": "science_plants",
    "cacheable": False,
    "sms_reply": "Which part absorbs water? 1. Root 2. Leaf 3. Flower",
    "ussd_menu": {
        "prompt": "Which part absorbs water?",
        "options": ["1. Root", "2. Leaf", "3. Flower"],
        "correct_option": "1",
        "tip": "Roots take in water.",
    },
}
app.generate_answer = lambda text: quiz_answer
ussd = app.lambda_handler(
    {"body": json.dumps({"sessionId": "demo", "text": "quiz plants"})}, None
)
assert ussd["statusCode"] == 200
assert ussd["body"].startswith("CON ")

print("SMS cache demo:", first["body"])
print("Second SMS response came from cache: yes")
print("USSD demo:", ussd["body"])
print("Local demo passed")
