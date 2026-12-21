# Tomato Live
FastAPI: order API, queue-driven dispatch worker, location ingestion, SSE tracking. Docs at `/docs`.

## Run
    pip install -r requirements.txt
    EVAL_MODE=1 JWT_SECRET=<32+ random chars> uvicorn app.main:app --workers 1
    python -m pytest

Env: `EVAL_MODE`, `JWT_SECRET` (required in production), `WEBHOOK_SECRET`, `ADMIN_PASSWORD`, `ANTHROPIC_API_KEY` (optional LLM support answers), `DISPATCH_RADIUS_M`, `OFFER_TTL_S`.

## Tracking
`GET /api/orders/:id/track` (SSE, `update` events). Use a Bearer header, or `?token=` for browser EventSource.

## Design answers
- **Double assignment:** all state changes run on one event loop with no `await` inside them, so check-and-assign is atomic. One pending offer per order; pending offers reserve rider capacity.
- **Late accept:** the offer is EXPIRED (by timer, and re-checked at accept time), so the rider gets `409 OFFER_EXPIRED`.
- **Location scaling:** a ping is an O(1) update to an in-memory grid (about 1.1 km cells). 100 riders at one ping per 5 s is 20 writes/s. To run several instances: Redis GEO for locations, Postgres with row locks / a unique constraint for assignment, Redis Streams for the queue and pub/sub for SSE.

## Limits
State is lost on restart and only one process is supported. Order body: `{restaurant_id, items:[{name,qty,price}], location}`; prices come from the client because there is no menu.
