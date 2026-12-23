# Tomato Live

Order dispatch and live tracking backend (FastAPI). Live: https://tomato-live-ycqj.onrender.com (docs at `/docs`).

## Setup
    pip install -r requirements.txt
    cp .env.example .env        # then export the variables (or set them in your host)
    EVAL_MODE=1 python -m uvicorn app.main:app --workers 1
    python -m pytest
Run exactly one worker: state is in memory (see ARCHITECTURE.md).

## Test logins
- **Quick:** `POST /api/eval/actors` (needs `EVAL_MODE=1`) returns riders, restaurants and customers with JWTs.
- **Real accounts:** `POST /api/auth/register` with `{email, password (8+), role: customer|restaurant|rider, location}` (restaurants need a location), then `POST /api/auth/login`.
- **Admin:** `POST /api/auth/login` with email `admin` and the `ADMIN_PASSWORD` env value.
- Send `Authorization: Bearer <token>`.

## Tracking
`GET /api/orders/:id/track` is SSE (`update` events with status, rider_location, eta_seconds). Use the Bearer header, or `?token=` from a browser.

## Scripts
- `python simulate.py <URL> 300 100` runs the full flow (payments, dispatch, delivery) and checks for double assignment and over-capacity.
- `python track_check.py <URL>` checks live tracking and ETA.

## Feature status
| Item | Status |
|---|---|
| M1 Auth, roles, validation, one error format | Done |
| M2 State machine, idempotent order creation | Done |
| M3 Rider locations, 60 s offline rule | Done (in-memory grid, not Redis/PostGIS) |
| M4 Dispatch, 30 s offers, race-safe | Done |
| M5 Live tracking and ETA | Done (ETA is straight-line distance at about 22 km/h) |
| M6 Signed payment webhook, replay protection | Done |
| M7 AI support, delay classification | Done. Model answers need `ANTHROPIC_API_KEY`, otherwise a template answer from real order data. `GET /api/ops/delays` (admin) classifies delay reasons |
| G1 Dispatch race test | Basic (`tests/test_dispatch.py`) |
| G2 Simulator | Done (`simulate.py`) |
| Bonus: rate limiting | Done (per user, 600/min; 60/min unauthenticated) |
| Bonus: batching, surge-aware assignment | Not built |

## Design answers
- **Double assignment:** check-and-assign runs on one event loop with no `await` inside; one pending offer per order; pending offers reserve rider capacity.
- **Late accept:** the offer is already EXPIRED, so the rider gets `409 OFFER_EXPIRED`.
- **Location scaling:** a ping is an O(1) grid update. At scale: Redis GEO, Postgres, Redis Streams.

## Known limits
Data is lost on restart and only one instance is supported. Order prices come from the client because there is no menu. The free host sleeps when idle.

## AI usage log
I built this with Claude (Anthropic) as a coding assistant. Claude drafted the architecture, the FastAPI code, the tests and the simulator scripts, and walked me through running, deploying and debugging them. I ran every test against the live deployment, fixed issues found that way (error format, test scripts), and I am responsible for the final code. The support endpoint can call a Claude model at runtime when an API key is set.
