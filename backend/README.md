# Santa's Gift Council Backend

A FastAPI backend for the gift recommendation app. It includes Groq-powered
recommendations from the Practical, Sentimental, and Chaotic elves, the elf
debate, Santa's final verdict, and saved gift history.

## Project layout

- `app/core/config.py` loads settings from environment variables and `.env`.
- `app/database/connection.py` creates the SQLAlchemy engine and provides a
  request-scoped database session dependency.
- `app/models/` defines the saved gift sessions, recommendations, debate,
  verdict, and selection tables.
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
  "created_at": "2026-12-14T01:52:13+00:00",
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

`created_at` is the session's database creation time, serialized with its UTC
offset. History endpoints return the same timestamp; clients can render it in
the viewer's local timezone.

The service calls Groq's asynchronous chat-completions API with JSON response
mode. All three elves receive the same recipient details as JSON data, while
their separate system prompts set different priorities: practical usefulness,
emotional meaning, and playful originality. Pydantic validates required fields
and data types; application validation additionally enforces the requested
elf, budget, and interest list. The session and all three suggestions are then
committed together in one database transaction. Recommendations do not make
external image requests or include generated image URLs.

The nullable `gift_suggestions.image_url` column is retained only for legacy
history compatibility. Existing values are preserved and may be returned when
reading an old session, but new recommendations do not populate or render
them. The obsolete generated-image cache table is removed by an idempotent
startup migration; gift sessions and their saved recommendation, debate, and
verdict records are not deleted.

Santa's verdict generation makes up to three attempts for invalid output or
transient request failures. If a verdict still cannot be generated, the saved
recommendations and debate remain available. To retry a missing verdict for an
owned session with a complete saved debate, call
`POST /api/gifts/history/{browser_session_id}/{session_id}/verdict/retry`.
Repeated calls return the existing verdict without generating another one.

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

## Frontend

The React/Vite frontend displays a local Christmas-themed gift illustration
instead of loading generated or historical image URLs. Static artwork under
`frontend/public/images/` is used for the workshop, elves, and decorations.
