# Santa's Gift Council Backend

A beginner-friendly FastAPI foundation for the gift recommendation app. This
stage stores gift-giver input and defines the data models and schemas. It does
not yet include recommendation endpoints, AI agents, Groq API calls, or a
frontend.

## Project layout

- `app/core/config.py` loads settings from environment variables and `.env`.
- `app/database/connection.py` creates the SQLAlchemy engine and provides a
  request-scoped database session dependency.
- `app/models/` defines the three SQLite tables and their relationships.
- `app/schemas/gift.py` defines Pydantic v2 request and response shapes.
- `app/routers/` and `app/services/` are reserved for later API and business
  logic.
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

`.env` is provided for local development and ignored by Git. It contains no
Groq secret. Keep any real `GROQ_API_KEY` in this backend-only file or in the
deployment environment; never put it in React/Vite environment variables.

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
