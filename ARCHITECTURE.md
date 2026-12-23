# Architecture

```
Clients (customer / restaurant / rider / admin, JWT)
        |
FastAPI app (single process, one asyncio event loop)
  Order API | Rider API | Payment webhook | Support API | SSE gateway | rate limiter
        |  order becomes READY -> order id enqueued
        v
asyncio.Queue -> Dispatch worker
  nearest online rider with free capacity -> 30 s offer -> accept, or expire and try the next rider
        |
In-memory state: users, orders, offers, idempotency keys, rider grid index, SSE subscribers
```

## Data model (in memory)
- **user**: id, role, lat/lng. Rider extras: capacity, last_seen, grid cell, active order ids, pending offer ids.
- **order**: id, customer_id, restaurant_id, rider_id, status, paid, items, total, pickup, drop, offer_id, tried riders.
- **offer**: id, order_id, rider_id, state (PENDING/ACCEPTED/EXPIRED), expires.
- **idempotency**: (customer, key) -> (body digest, order id). **events**: processed webhook ids.

## Flow
PLACED -> (webhook payment.succeeded) -> restaurant ACCEPTED -> READY -> dispatch -> rider accepts -> PICKED_UP -> DELIVERED. Cancellation: customer from PLACED; restaurant until READY. Illegal moves return 409.

## Trade-offs
- **In-memory state on one instance:** check-and-assign is atomic because one event loop runs it with no `await` inside, and the code stays small. Cost: data is lost on restart and it can't scale across servers.
- **Grid index instead of Redis GEO/PostGIS:** fast O(1) writes and cheap nearest search at this scale (about 20 writes/s for 100 riders). Cost: not shared between processes.
- **Pending offers reserve capacity:** a rider can never exceed capacity. Cost: a rider with unanswered offers can't receive more until they expire.
- **Straight-line ETA at about 22 km/h:** simple and updates on every ping. Cost: ignores roads and traffic.
- **Idempotency and webhooks:** same key and body returns the same order; same key with a different body returns 409; a repeated webhook id returns 409.

## Production path
Redis GEO for locations, Postgres for orders (row locks or a unique constraint on assignment), Redis Streams for dispatch, Redis pub/sub for SSE, several instances behind a load balancer.
