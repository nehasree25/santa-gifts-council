# Santa's Gift Council

The React frontend uses the existing FastAPI backend for recommendations and saved gift history. It does not call AI providers directly or offer a gift-selection flow. Gift illustrations are static UI artwork; recommendation responses are not used to load external images.

## Run locally

1. Copy `.env.example` to `.env.local` and set `VITE_API_BASE_URL` to the FastAPI base URL.
2. Install dependencies with `npm install`.
3. Start the frontend with `npm run dev`.

The browser keeps one anonymous UUID in local storage and sends it with supported API requests.

## Existing API routes used

- `POST /api/gifts/recommend/` — create a recommendation session.
- `GET /api/gifts/history/{browser_session_id}` — list saved sessions for this browser.
- `GET /api/gifts/history/{browser_session_id}/{session_id}` — retrieve a saved session without generating new recommendations or images.

Santa's verdict is displayed as the final decision when the backend returns one. If it is unavailable, the UI says so and still displays the returned recommendations.
