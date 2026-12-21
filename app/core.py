import asyncio, math, os, time, uuid, collections
import jwt
from fastapi import Header, HTTPException

JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-change-me-32-bytes-minimum!!")
RADIUS_M = float(os.getenv("DISPATCH_RADIUS_M", 5000))
OFFER_TTL = float(os.getenv("OFFER_TTL_S", 30))
STALE_S = 60
DONE = {"DELIVERED", "CANCELLED"}

# In-memory store. Safe because ONE event loop mutates it and no critical
# section contains an await. Run exactly one worker process.
users, orders, offers, idem, events = {}, {}, {}, {}, set()
grid = collections.defaultdict(set)          # cell -> rider ids
subs = collections.defaultdict(set)          # order id -> SSE queues
dispatch_q: asyncio.Queue = asyncio.Queue()

def fail(status, code, message):
    raise HTTPException(status, {"code": code, "message": message})

def new_id(p): return f"{p}_{uuid.uuid4().hex[:12]}"

def add_user(role, lat=None, lng=None, capacity=2):
    u = {"id": new_id(role), "role": role, "lat": lat, "lng": lng}
    if role == "rider":
        u.update(capacity=capacity, seen=0, cell=None, active=set(), pending=set())
    users[u["id"]] = u
    if role == "rider" and lat is not None: move(u, lat, lng)
    return u

def token(u):
    return jwt.encode({"sub": u["id"], "role": u["role"], "exp": int(time.time()) + 86400}, JWT_SECRET, "HS256")

def decode(raw):
    try: u = users.get(jwt.decode(raw, JWT_SECRET, algorithms=["HS256"])["sub"])
    except jwt.PyJWTError: u = None
    return u or fail(401, "UNAUTHORIZED", "Invalid or expired token")

def auth(*roles):
    async def dep(authorization: str = Header("")):
        u = decode(authorization.removeprefix("Bearer ").strip())
        if roles and u["role"] not in roles + ("admin",): fail(403, "FORBIDDEN", "Role not allowed")
        return u
    return dep

def dist(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2-p1)/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(math.radians(b[1]-a[1])/2)**2
    return 12742000 * math.asin(math.sqrt(h))

def cell(lat, lng): return (math.floor(lat*100), math.floor(lng*100))

def move(r, lat, lng):
    c = cell(lat, lng)
    if r["cell"] != c:
        grid[r["cell"]].discard(r["id"]); grid[c].add(r["id"]); r["cell"] = c
    r.update(lat=lat, lng=lng, seen=time.time())

def online(r): return time.time() - r["seen"] < STALE_S
def has_room(r): return len(r["active"]) + len(r["pending"]) < r["capacity"]

def nearest(point, exclude):
    cx, cy = cell(*point); k = int(RADIUS_M / 1000) + 1; best = None
    for x in range(cx-k, cx+k+1):
        for y in range(cy-k, cy+k+1):
            for rid in grid.get((x, y), ()):
                r = users[rid]
                if rid in exclude or not online(r) or not has_room(r): continue
                d = dist(point, (r["lat"], r["lng"]))
                if d <= RADIUS_M and (best is None or d < best[0]): best = (d, r)
    return best and best[1]

def eta_seconds(o):
    if o["status"] in DONE: return 0
    r = users.get(o["rider_id"])
    if not r or r["lat"] is None: return None
    here, rest, drop = (r["lat"], r["lng"]), o["pickup"], o["drop"]
    metres = dist(here, drop) if o["status"] == "PICKED_UP" else dist(here, rest) + dist(rest, drop)
    return int(metres / 6)   # about 22 km/h

def view(o):
    r = users.get(o["rider_id"])
    return {k: o[k] for k in ("id", "status", "total", "paid", "items", "customer_id", "restaurant_id", "rider_id", "created_at")} | {
        "eta_seconds": eta_seconds(o),
        "rider_location": {"lat": r["lat"], "lng": r["lng"]} if r and o["status"] not in DONE else None}

def publish(o):
    for q in subs.get(o["id"], ()): q.put_nowait(view(o))
