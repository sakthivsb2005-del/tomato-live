import asyncio, hashlib, hmac, json, os, random, time
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteError
from .core import *
from . import dispatch, support

@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(dispatch.worker())
    yield
    task.cancel()

app = FastAPI(title="Tomato Live", lifespan=lifespan)

def error(status, code, message):
    return JSONResponse({"error": {"code": code, "message": message}}, status)

@app.exception_handler(StarletteError)
async def on_http(_, e):
    d = e.detail if isinstance(e.detail, dict) else {"code": "HTTP_ERROR", "message": str(e.detail)}
    return error(e.status_code, d["code"], d["message"])

@app.exception_handler(RequestValidationError)
async def on_invalid(_, e):
    x = e.errors()[0]
    return error(422, "VALIDATION_ERROR", f"{'.'.join(map(str, x['loc']))}: {x['msg']}")

class Point(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)

class Account(BaseModel):
    email: str = Field(min_length=3)
    password: str = Field(min_length=8)
    role: Literal["customer", "restaurant", "rider"] = "customer"
    location: Point | None = None

accounts = {}
def pw_hash(p, salt): return hashlib.pbkdf2_hmac("sha256", p.encode(), salt, 100_000)

@app.post("/api/auth/register", status_code=201)
async def register(a: Account):
    if a.email in accounts: fail(409, "EMAIL_TAKEN", "Email already registered")
    if a.role == "restaurant" and not a.location: fail(422, "VALIDATION_ERROR", "location is required")
    loc = a.location
    u = add_user(a.role, loc and loc.lat, loc and loc.lng)
    salt = os.urandom(16)
    accounts[a.email] = (u["id"], salt, pw_hash(a.password, salt))
    return {"id": u["id"], "token": token(u)}

class Login(BaseModel):
    email: str
    password: str

@app.post("/api/auth/login")
async def login(a: Login):
    admin = os.getenv("ADMIN_PASSWORD")
    if a.email == "admin" and admin and hmac.compare_digest(a.password.encode(), admin.encode()):
        return {"token": token(add_user("admin"))}
    rec = accounts.get(a.email)
    if not rec or not hmac.compare_digest(rec[2], pw_hash(a.password, rec[1])):
        fail(401, "BAD_CREDENTIALS", "Wrong email or password")
    return {"token": token(users[rec[0]])}

class Actors(BaseModel):
    riders: int = Field(0, ge=0, le=1000)
    restaurants: int = Field(0, ge=0, le=500)
    customers: int = Field(0, ge=0, le=2000)
    near: Point
    rider_capacity: int = Field(2, ge=1, le=10)

@app.post("/api/eval/actors")
async def actors(a: Actors):
    if os.getenv("EVAL_MODE") != "1": fail(404, "NOT_FOUND", "Not found")
    def make(role):
        u = add_user(role, a.near.lat + random.uniform(-.01, .01), a.near.lng + random.uniform(-.01, .01), a.rider_capacity)
        return {"id": u["id"], "token": token(u)} | ({"capacity": u["capacity"]} if role == "rider" else {})
    return {f"{r}s": [make(r) for _ in range(getattr(a, f"{r}s"))] for r in ("rider", "restaurant", "customer")}

class Item(BaseModel):
    name: str = "item"
    qty: int = Field(1, ge=1, le=50)
    price: float = Field(100, gt=0)

class NewOrder(BaseModel):
    restaurant_id: str
    items: list[Item] = Field(default_factory=lambda: [Item()], min_length=1)
    location: Point | None = None

@app.post("/api/orders", status_code=201)
async def create_order(body: NewOrder, idempotency_key: str = Header(min_length=1), u=Depends(auth("customer"))):
    key, digest = (u["id"], idempotency_key), body.model_dump_json()
    if key in idem:
        if idem[key][0] != digest: fail(409, "IDEMPOTENCY_CONFLICT", "Key reused with a different body")
        return view(orders[idem[key][1]])
    rest = users.get(body.restaurant_id)
    if not rest or rest["role"] != "restaurant": fail(404, "NOT_FOUND", "Restaurant not found")
    pickup = (rest["lat"], rest["lng"])
    oid = new_id("order")
    orders[oid] = {"id": oid, "customer_id": u["id"], "restaurant_id": rest["id"], "rider_id": None, "status": "PLACED",
                   "paid": False, "items": [i.model_dump() for i in body.items],
                   "total": round(sum(i.qty * i.price for i in body.items), 2), "pickup": pickup,
                   "drop": (body.location.lat, body.location.lng) if body.location else (pickup[0] + .01, pickup[1]),
                   "created_at": time.time(), "offer_id": None, "tried": set()}
    idem[key] = (digest, oid)
    return view(orders[oid])

def visible(oid, u):
    o = orders.get(oid)
    if not o or (u["role"] != "admin" and u["id"] not in (o["customer_id"], o["restaurant_id"], o["rider_id"])):
        fail(404, "NOT_FOUND", "Order not found")
    return o

class Status(BaseModel):
    status: Literal["PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]

# (from, to) -> roles allowed (admin always allowed)
MOVES = {("PLACED", "ACCEPTED"): {"restaurant"}, ("ACCEPTED", "READY"): {"restaurant"},
         ("READY", "PICKED_UP"): {"rider"}, ("PICKED_UP", "DELIVERED"): {"rider"},
         ("PLACED", "CANCELLED"): {"customer", "restaurant"}, ("ACCEPTED", "CANCELLED"): {"restaurant"},
         ("READY", "CANCELLED"): {"restaurant"}}

@app.post("/api/orders/{oid}/status")
async def set_status(oid: str, body: Status, u=Depends(auth())):
    o = visible(oid, u)
    allowed = MOVES.get((o["status"], body.status))
    if allowed is None: fail(409, "ILLEGAL_TRANSITION", f"{o['status']} -> {body.status} is not allowed")
    if u["role"] != "admin" and u["role"] not in allowed: fail(403, "FORBIDDEN", "Role not allowed")
    if body.status == "ACCEPTED" and not o["paid"]: fail(409, "PAYMENT_REQUIRED", "Payment has not succeeded")
    if body.status == "PICKED_UP" and not o["rider_id"]: fail(409, "NO_RIDER", "No rider assigned")
    o["status"] = body.status
    if body.status in DONE:
        if o["rider_id"]: users[o["rider_id"]]["active"].discard(oid)
        if o["offer_id"]: dispatch.expire(o["offer_id"])
    if body.status == "READY": dispatch_q.put_nowait(oid)
    publish(o)
    return view(o)

def own_rider(rid, u):
    r = users.get(rid)
    if not r or r["role"] != "rider": fail(404, "NOT_FOUND", "Rider not found")
    if u["role"] != "admin" and u["id"] != rid: fail(403, "FORBIDDEN", "Not your rider account")
    return r

@app.post("/api/riders/{rid}/location")
async def location(rid: str, p: Point, u=Depends(auth("rider"))):
    r = own_rider(rid, u)
    move(r, p.lat, p.lng)
    for oid in r["active"]: publish(orders[oid])
    return {"ok": True}

@app.get("/api/riders/{rid}/offers")
async def list_offers(rid: str, u=Depends(auth("rider"))):
    r = own_rider(rid, u)
    return {"offers": [{"offer_id": f, "order_id": offers[f]["order_id"]} for f in r["pending"] if offers[f]["expires"] > time.time()]}

@app.post("/api/riders/{rid}/offers/{fid}/accept")
async def accept(rid: str, fid: str, u=Depends(auth("rider"))):
    return view(dispatch.accept(own_rider(rid, u), fid))

@app.get("/api/orders/{oid}")
async def get_order(oid: str, u=Depends(auth())):
    return view(visible(oid, u))

@app.get("/api/orders/{oid}/track")
async def track(oid: str, token: str = "", authorization: str = Header("")):
    o = visible(oid, decode(token or authorization.removeprefix("Bearer ").strip()))
    async def stream():
        q = asyncio.Queue(); subs[oid].add(q); q.put_nowait(view(o))
        try:
            while True:
                try: data = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"; continue
                yield f"event: update\ndata: {json.dumps(data)}\n\n"
                if data["status"] in DONE: break
        finally:
            subs[oid].discard(q)
    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@app.post("/api/payments/webhook")
async def webhook(req: Request, x_signature: str = Header("")):
    raw = await req.body()
    try:
        parts = dict(p.split("=", 1) for p in x_signature.split(","))
        t, sig = int(parts["t"]), parts["v1"].encode()
    except (ValueError, KeyError): fail(401, "BAD_SIGNATURE", "Malformed signature")
    secret = os.getenv("WEBHOOK_SECRET", "whsec_aiopen_r2_test").encode()
    good = hmac.new(secret, f"{parts['t']}.".encode() + raw, hashlib.sha256).hexdigest().encode()
    if not hmac.compare_digest(good, sig): fail(401, "BAD_SIGNATURE", "Signature mismatch")
    if abs(time.time() - t) > 300: fail(401, "STALE_SIGNATURE", "Timestamp outside tolerance")
    try:
        ev = json.loads(raw); eid, kind = str(ev["id"]), ev["type"]
        o = orders.get(ev["data"]["order_id"]); amount = float(ev["data"]["amount"])
    except (ValueError, KeyError, TypeError): fail(400, "BAD_EVENT", "Malformed event")
    if eid in events: fail(409, "REPLAYED_EVENT", "Event already processed")
    if kind != "payment.succeeded" or not o: fail(400, "BAD_EVENT", "Unknown type or order")
    if abs(amount - o["total"]) > .005: fail(400, "AMOUNT_MISMATCH", "Amount does not match total")
    if o["status"] == "CANCELLED": fail(409, "ORDER_CANCELLED", "Order was cancelled")
    events.add(eid); o["paid"] = True; publish(o)
    return {"ok": True}

class Question(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    order_id: str | None = None

@app.post("/api/support/ask")
async def ask(q: Question, u=Depends(auth("customer"))):
    return await support.ask(u, q.question, q.order_id)

@app.get("/api/ops/delays")
async def delays(u=Depends(auth("admin"))):
    return {"delays": [{"order_id": o["id"], "reason": support.delay_reason(o)} for o in orders.values() if o["status"] not in DONE]}
from fastapi.responses import RedirectResponse

@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def home():
    return RedirectResponse("/docs")
import collections
hits = collections.defaultdict(collections.deque)
LIMIT = int(os.getenv("RATE_LIMIT", 600))
FREE = ("/docs", "/openapi.json", "/api/eval", "/api/payments/webhook")

@app.middleware("http")
async def rate_limit(req: Request, call_next):
    p = req.url.path
    if p == "/" or p.startswith(FREE):
        return await call_next(req)
    tok = req.headers.get("authorization")
    ip = req.headers.get("x-forwarded-for", "").split(",")[0].strip() or (req.client.host if req.client else "?")
    key, cap = (tok, LIMIT) if tok else (ip, 60)
    now = time.time()
    q = hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= cap:
        r = error(429, "RATE_LIMITED", "Too many requests, slow down")
        r.headers["Retry-After"] = "10"
        return r
    q.append(now)
    if len(hits) > 20000:
        for k in [k for k, v in hits.items() if not v or now - v[-1] > 60]:
            hits.pop(k, None)
    return await call_next(req)