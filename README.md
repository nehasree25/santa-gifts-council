# Santa's Gift Council

Santa's Gift Council is a full-stack gift recommendation app with a festive, Christmas-themed interface. It gathers details about the gift recipient, asks a practical elf, sentimental elf, and chaotic elf for ideas, then produces a final verdict from Santa.

The app saves recommendation sessions and lets users reopen them from their browser's gift history.

## Features

- Generate three personalized gift recommendations from the council of elves
- Receive a Santa verdict explaining the winning gift
- Review an elf debate between the three recommendations
- Save councils in a SQLite database
- Browse and reopen saved gift history for the current browser
- Retry Santa's verdict for an existing saved session
- Festive React interface with responsive styling and animated artwork

## Tech Stack

- Frontend: React, TypeScript, Vite
- Backend: FastAPI, SQLAlchemy, Pydantic
- Database: SQLite
- AI provider: Groq

## Project Structure

```text
.
|-- backend/
|   |-- app/
|   |   |-- core/
|   |   |-- database/
|   |   |-- models/
|   |   |-- routers/
|   |   |-- schemas/
|   |   `-- services/
|   |-- .env.example
|   |-- main.py
|   `-- requirements.txt
`-- frontend/
    |-- public/
    |-- src/
    |   |-- services/
    |   `-- App.tsx
    |-- .env.example
    `-- package.json
```

## Prerequisites

- Python 3.10 or newer
- Node.js 20 or newer
- npm
- A Groq API key

## Setup

### 1. Clone the repository

```powershell
git clone https://github.com/nehasree25/santa-gifts-council.git
cd santa-gifts-council
```

### 2. Configure the backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `backend\.env` and set `GROQ_API_KEY` to your Groq API key. The remaining values have local-development defaults.

```dotenv
APP_NAME=Santa's Gift Council
DEBUG=True
DATABASE_URL=sqlite:///./santa_gift_council.db
FRONTEND_URL=http://localhost:5173
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-20b
```

### 3. Start the backend

From the `backend` directory:

```powershell
python main.py
```

The API will be available at `http://127.0.0.1:8000`. The interactive documentation is available at `http://127.0.0.1:8000/docs`.

### 4. Configure the frontend

Open a second terminal:

```powershell
cd frontend
npm install
Copy-Item .env.example .env
```

The default frontend environment file points to the local API:

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

### 5. Start the frontend

```powershell
npm run dev
```

Open `http://localhost:5173` in a browser.

## Using the App

1. Enter the recipient's name, relationship, interests, budget, currency, and occasion.
2. Optionally add gift preferences or constraints.
3. Submit the form to create a gift council.
4. Review the three elf recommendations, elf debate, and Santa's final verdict.
5. Open **Gift history** to browse saved councils from the current browser.

Each browser receives an anonymous session ID stored locally. Saved gift history is scoped to that browser session ID.

## API Overview

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Application welcome message |
| `GET` | `/health` | API health check |
| `POST` | `/api/gifts/recommend/` | Generate and save recommendations |
| `GET` | `/api/gifts/history/{browser_session_id}` | List saved gift sessions |
| `GET` | `/api/gifts/history/{browser_session_id}/{session_id}` | Open a saved gift session |
| `POST` | `/api/gifts/history/{browser_session_id}/{session_id}/verdict/retry` | Retry Santa's verdict |

Full request and response schemas are available through Swagger UI at `/docs` or ReDoc at `/redoc`.

## Frontend Scripts

```powershell
npm run dev
npm run build
npm run lint
npm run preview
```

Run these commands from the `frontend` directory.

## Database

The backend uses SQLite by default and stores the database in `backend/santa_gift_council.db`. Tables and required schema migrations are created automatically when the API starts.

## Environment Variables

### Backend

| Variable | Purpose | Default |
| --- | --- | --- |
| `APP_NAME` | API display name | `Santa's Gift Council` |
| `DEBUG` | FastAPI debug mode | `True` |
| `DATABASE_URL` | SQLAlchemy database URL | `sqlite:///./santa_gift_council.db` |
| `FRONTEND_URL` | Allowed CORS frontend origin | `http://localhost:5173` |
| `GROQ_API_KEY` | Groq API key | Not set (required) |
| `GROQ_MODEL` | Groq model used for generated content | `openai/gpt-oss-20b` |

### Frontend

| Variable | Purpose | Default |
| --- | --- | --- |
| `VITE_API_BASE_URL` | Base URL of the FastAPI backend | `http://127.0.0.1:8000` |
