# Pocket Tutor

Pocket Tutor is an AWS Lambda backend that provides short tutoring answers over SMS and USSD. It is designed for students using basic phones or unreliable internet connections.

The backend accepts Africa's Talking webhook requests through Amazon API Gateway, checks DynamoDB for previously generated explanations, and uses Google Gemini when no cached answer exists.

## Features

- SMS and USSD webhook support.
- API Gateway proxy event parsing for form-encoded and JSON payloads.
- Short, plain-ASCII replies for feature phones.
- Gemini-generated explanations, quizzes, and follow-up responses.
- DynamoDB caching for repeat explanation requests.
- AWS SAM deployment configuration.
- Dependency-free local handler test using in-memory fakes.

## Project files

| File | Purpose |
| --- | --- |
| `lambda_function.py` | Lambda handler, webhook parsing, Gemini calls, response formatting, and DynamoDB caching. |
| `template.yaml` | AWS SAM template for Lambda, API Gateway, IAM permissions, and DynamoDB. |
| `requirements.txt` | Python dependencies used by the deployed Lambda function. |
| `local_test.py` | Local SMS cache and USSD response test without AWS credentials. |

## How requests work

1. Africa's Talking sends an SMS or USSD request to the API Gateway `/webhook` endpoint.
2. The Lambda function identifies the channel and extracts the student's message.
3. The function checks DynamoDB using a normalized request key.
4. A cached explanation is returned when one exists.
5. Otherwise, Gemini creates a constrained JSON response.
6. The function returns an SMS response or an Africa's Talking `CON` or `END` USSD response.

Only cacheable `EXPLAIN` responses are stored. Quiz, follow-up, and off-topic responses are generated without being cached.

## Requirements

- Python 3.12 for the deployed function.
- [AWS CLI](https://aws.amazon.com/cli/).
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
- An AWS account with permission to create Lambda, API Gateway, DynamoDB, and IAM resources.
- A Google Gemini API key.
- An Africa's Talking account if you want to connect real SMS or USSD traffic.

## Run the local test

The local test replaces DynamoDB and Gemini with in-memory fakes. It does not need AWS credentials, a Gemini API key, or installed project dependencies.

```powershell
python local_test.py
```

A successful run prints the SMS response, confirms that the second request used the cache, prints a USSD response, and ends with `Local demo passed`.

## Build and deploy with AWS SAM

Configure AWS credentials first, then run the following commands from the project directory:

```powershell
sam build
sam deploy --guided
```

During the guided deployment:

- Enter a CloudFormation stack name and AWS Region.
- Provide the Gemini API key when prompted for `GeminiApiKey`.
- Keep the default Gemini model or provide another supported model name.
- Allow SAM to save the deployment settings if you want to reuse them.

After deployment, SAM prints the `WebhookUrl` output. Use that URL as the Africa's Talking SMS callback URL and USSD callback URL for the products you enable.

The template stores the API key as a masked CloudFormation parameter and injects it into the Lambda environment. For production, use AWS Secrets Manager or AWS Systems Manager Parameter Store instead of passing a long-lived key directly through deployment parameters.

## Webhook examples

### SMS form payload

```text
from=%2B256700000000&text=What+is+a+fraction%3F
```

### USSD JSON payload

```json
{
  "sessionId": "abc123",
  "serviceCode": "*123#",
  "phoneNumber": "+256700000000",
  "text": "What is photosynthesis?"
}
```

The handler also accepts direct JSON and API Gateway query-string parameters. SMS replies are limited to 155 ASCII characters. USSD prompts are limited to 120 characters.

## Environment variables

| Variable | Description | Default |
| --- | --- | --- |
| `CACHE_TABLE_NAME` | DynamoDB table used for cached explanations. | `PocketTutorCache` |
| `GEMINI_API_KEY` | Google Gemini API key. | Required in AWS |
| `GEMINI_MODEL` | Gemini model used to generate answers. | `gemini-2.0-flash` |
| `LOG_LEVEL` | Python logging level. | `INFO` |

## Push this project to GitHub

Create an empty repository on GitHub, then run these commands from this directory. Replace the URL with your repository URL.

```powershell
git init
git branch -M main
git add README.md lambda_function.py local_test.py requirements.txt template.yaml
git commit -m "Initial Pocket Tutor backend"
git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git
git push -u origin main
```

Do not commit API keys, AWS credentials, `.aws` files, virtual environments, or Python cache files. Before the first push, remove any accidentally staged secrets and add a `.gitignore` for local-only files.

## License

No license has been selected yet. Add a license before distributing this project publicly.
