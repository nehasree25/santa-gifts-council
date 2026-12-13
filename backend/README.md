# Santa's Gift Council Backend

A beginner-friendly FastAPI foundation for the gift recommendation app. This
stage includes the Groq-powered Practical, Sentimental, and Chaotic elves. It
does not yet include Santa's final verdict, debate logic, or a frontend.

## Project layout

- `app/core/config.py` loads settings from environment variables and `.env`.
- `app/database/connection.py` creates the SQLAlchemy engine and provides a
  request-scoped database session dependency.
- `app/models/` defines the three SQLite tables and their relationships.
- `app/schemas/gift.py` defines Pydantic v2 request and response shapes.
- `app/schemas/recommendation.py` validates recommendation requests and
  responses.
- `app/services/groq_service.py` makes reusable asynchronous Groq calls.
- `app/services/elf_service.py` runs each personality and validates model
  output, budget, and matched interests.
- `app/services/prompt_templates.py` keeps the three system prompts separate.
- `app/routers/recommendation.py` saves the session and all three suggestions
  after successful generation.
- `app/main.py` configures FastAPI, CORS, error handling, startup table
  creation, and the root and health endpoints.
- `main.py` is a convenience launcher for local development.

The selection table uses a composite foreign key to require that a selected
suggestion belongs to the same session. SQLite foreign-key enforcement is
explicitly enabled for every connection.

## Install

In PowerShell, open this folder (`backend`) and run:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell prevents environment activation, run the virtual environment's
Python directly instead:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`.env` is local backend configuration and is ignored by Git. Copy
`.env.example` to `.env`, then set `GROQ_API_KEY` in that backend-only file.
Keep your real key private and never put it in React/Vite environment variables.
Pollinations Classic image generation requires no API key. Its availability
and anonymous per-IP rate limits are best-effort and may change.
`IMAGE_GENERATION_ENABLED=True` enables it;
`IMAGE_GENERATION_DELAY=45` spaces sequential image requests according to the
documented anonymous limit; `IMAGE_REQUEST_TIMEOUT=60` bounds each HTTP
request; and `IMAGE_RATE_LIMIT_MAX_RETRY_DELAY=90` caps a single rate-limit
retry wait.

The configured default, `openai/gpt-oss-20b`, is listed in Groq's production
model catalog and supports JSON Object Mode. Groq lists Developer-plan rates
for it, but account access can still vary; verify it with the authenticated
models check below before relying on it.

To test connectivity and whether your own account lists the configured model,
run this from `backend`. It prints only a yes/no result, never the API key:

```powershell
@'
import asyncio
from groq import AsyncGroq
from app.core.config import settings

async def check_groq():
    client = AsyncGroq(api_key=settings.groq_api_key)
    try:
        models = await client.models.list()
        available = any(model.id == settings.groq_model for model in models.data)
        print("Configured model available to this account:", available)
    finally:
        await client.close()

asyncio.run(check_groq())
'@ | python -
```

## Start the server

From the `backend` folder:

```powershell
uvicorn app.main:app --reload
```

Alternatively, run `python main.py`. Open Swagger UI at
<http://127.0.0.1:8000/docs>.

## Check the API

In a second PowerShell window:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/
Invoke-RestMethod http://127.0.0.1:8000/health
```

Expected root response:

```json
{
  "message": "Welcome to Santa's Gift Council!",
  "docs": "/docs"
}
```

Expected health response:

```json
{
  "status": "healthy",
  "application": "Santa's Gift Council"
}
```

The first server startup creates `santa_gift_council.db` in the working
directory and creates the `gift_sessions`, `gift_suggestions`, and
`gift_selections` tables. You can verify table creation with Python:

```powershell
python -c "from sqlalchemy import inspect; from app.database.connection import engine; print(inspect(engine).get_table_names())"
```

The health endpoint checks that the API process is responding; it is not a
database connectivity probe.

## Generate three gift recommendations

Use Swagger UI at <http://127.0.0.1:8000/docs>, open
`POST /api/gifts/recommend/`, and try this request:

```json
{
  "recipient_name": "Father",
  "relationship": "Father",
  "recipient_interests": ["Gardening", "Reading", "Technology"],
  "budget": 2000,
  "currency": "INR",
  "occasion": "Christmas",
  "additional_preferences": "He enjoys useful and personalized gifts."
}
```

PowerShell curl (or `curl.exe`) example:

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/gifts/recommend/ `
  -H "Content-Type: application/json" `
  -d '{"recipient_name":"Father","relationship":"Father","recipient_interests":["Gardening","Reading","Technology"],"budget":2000,"currency":"INR","occasion":"Christmas","additional_preferences":"Useful and personalized gifts."}'
```

The endpoint responds with status `201` and a JSON object containing the new
`session_id`, recipient name, and three recommendations. Every suggestion's
`estimated_price` is checked against the budget, and its matched interests must
be present in the request. The word “estimated” is intentional; the service
does not check live store inventory or market prices. If Groq returns invalid
JSON or an invalid recommendation, that elf receives one corrective retry. If
any elf still fails, the request returns an error and does not save a partial
session.

Example response shape (the actual gift ideas, descriptions, and estimates are
generated on each request):

```json
{
  "session_id": 1,
  "recipient_name": "Father",
  "recommendations": [
    {
      "elf_type": "practical",
      "gift_name": "Generated practical idea",
      "description": "A useful gift that fits the recipient's interests.",
      "estimated_price": 1200,
      "reasoning": "Why this is useful to the recipient.",
      "matched_interests": ["Gardening"],
      "why_it_is_special": "How it fits this recipient."
    },
    {
      "elf_type": "sentimental",
      "gift_name": "Generated sentimental idea",
      "description": "A meaningful gift connected to the relationship.",
      "estimated_price": 1500,
      "reasoning": "Why it could create a meaningful connection.",
      "matched_interests": ["Reading"],
      "why_it_is_special": "What makes the idea personal."
    },
    {
      "elf_type": "chaotic",
      "gift_name": "Generated creative idea",
      "description": "An unusual idea connected to the recipient's hobbies.",
      "estimated_price": 1900,
      "reasoning": "Why the unexpected idea suits the recipient.",
      "matched_interests": ["Technology", "Gardening"],
      "why_it_is_special": "What makes it memorable."
    }
  ]
}
```

The service calls Groq's asynchronous chat-completions API with JSON response
mode. All three elves receive the same recipient details as JSON data, while
their separate system prompts set different priorities: practical usefulness,
emotional meaning, and playful originality. Pydantic validates required fields
and data types; application validation additionally enforces the requested
elf, budget, and interest list. The session and all three suggestions are then
committed together in one database transaction.

After Groq has returned all three recommendations, the backend requests one
image per gift from Pollinations Classic using the documented
`https://image.pollinations.ai/prompt/{URL-encoded prompt}` endpoint and
supported `width=768` and `height=768` parameters. The prompt uses each gift's
name and description. Requests are sequential with a configurable delay. HTTP
429 and rate-limited HTTP 402 responses honor `Retry-After` when available and
allow at most one bounded retry. Empty, non-image, timed-out, and failed
responses produce `image_url: null`; the gift recommendations still succeed.
Set `IMAGE_GENERATION_ENABLED=False` to skip image requests.

The Classic API is anonymous and rate-limited, with no uptime guarantee; its
terms, limits, and availability may change. The service does not promise that
image generation is permanently free or always available.

The `gift_suggestions.image_url` column is nullable. On startup, a small
SQLite migration adds it with `ALTER TABLE` only if it is missing; existing
recommendation records are retained and receive `NULL` for this new field.
New image URLs are saved with their suggestions. This endpoint generates an
image only when creating a new recommendation; it does not regenerate images
for previously saved records. Pollinations may cache image URLs, and its
availability and retention behavior are outside this backend's control.

### Troubleshooting a `502` response

The API response now distinguishes a rejected key, an unavailable model, a
rejected request, and a timeout. The server log records only the Groq error
class and HTTP status; it does not log the key, prompt, or provider response
body. If the configured model is unavailable to your account, use the
account-check command above, select a model that the account lists, update
`GROQ_MODEL` in `.env`, and restart Uvicorn. A final log message
like `Elf response failed schema validation` or `Elf response failed
recommendation checks` instead means the provider responded but its output did
not pass validation.

## Test recommendation behavior

The tests use fake Groq responses, so they check parsing, retry behavior,
budget enforcement, API validation, and SQLite persistence without making paid
or credentialed provider calls:

```powershell
python -m unittest discover -s tests -v
```

To check the configured model against your own account, consult Groq's
authenticated models endpoint or make a recommendation request after placing
your own API key in the backend `.env`. Never paste the key into source code,
React, or a chat message.

## Frontend status

This workspace currently contains no React/Vite application or recommendation
card components, so no frontend files were changed. When the frontend is
available, render each recommendation's `image_url`; show a local Christmas
fallback when it is `null` or the image's `onError` fires, and use an
aspect-ratio container with `object-fit: cover` to avoid distortion.
