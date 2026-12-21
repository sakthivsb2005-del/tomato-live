"""Usage: python simulate.py BASE_URL [orders] [riders]"""
import asyncio, hashlib, hmac, json, random, sys, time, uuid
import httpx

BASE = sys.argv[1].rstrip("/")
N_ORDERS = int(sys.argv[2]) if len(sys.argv) > 2 else 10
N_RIDERS = int(sys.argv[3]) if len(sys.argv) > 3 else 5
SECRET = b"whsec_aiopen_r2_test"
LAT, LNG = 12.74, 77.83

assigned, load, delivered, problems = {}, {}, set(), []
limit = asyncio.Semaphore(20)

async def call(c, method, url, who=None, expect=(200, 201), **kw):
    headers = kw.pop("headers", {})
    if who: headers["Authorization"] = f"Bearer {who['token']}"
    async with limit:
        r = await c.request(method, url, headers=headers, **kw)
    if r.status_code not in expect:
        problems.append(f"{method} {url} -> {r.status_code} {r.text[:120]}")
    return r

def signed(body):
    t = int(time.time())
    sig = hmac.new(SECRET, f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return {"X-Signature": f"t={t},v1={sig}"}

async def place(c, cust, rest):
    r = await call(c, "POST", "/api/orders", cust, json={"restaurant_id": rest["id"]},
                   headers={"Idempotency-Key": uuid.uuid4().hex})
    o = r.json()
    body = json.dumps({"id": uuid.uuid4().hex, "type": "payment.succeeded",
                       "data": {"order_id": o["id"], "amount": o["total"]}}).encode()
    url = "/api/payments/webhook"
    await call(c, "POST", url, content=body, headers={"X-Signature": "t=1,v1=bad"}, expect=(401,))
    await call(c, "POST", url, content=body, headers=signed(body))
    await call(c, "POST", url, content=body, headers=signed(body), expect=(409,))
    for s in ("ACCEPTED", "READY"):
        await call(c, "POST", f"/api/orders/{o['id']}/status", rest, json={"status": s})

async def finish(c, rider, oid):
    await asyncio.sleep(3)
    url = f"/api/orders/{oid}/status"
    await call(c, "POST", url, rider, json={"status": "PICKED_UP"})
    await call(c, "POST", url, rider, json={"status": "DELIVERED"})
    load[rider["id"]].discard(oid)
    delivered.add(oid)

async def ride(c, rider, tasks):
    base = f"/api/riders/{rider['id']}"
    mine, last_ping = load.setdefault(rider["id"], set()), 0
    while len(delivered) < N_ORDERS:
        if time.time() - last_ping > 5:
            last_ping = time.time()
            await call(c, "POST", base + "/location", rider,
                       json={"lat": LAT + random.uniform(-.01, .01), "lng": LNG + random.uniform(-.01, .01)})
        offers = (await call(c, "GET", base + "/offers", rider)).json().get("offers", [])
        for f in offers:
            r = await call(c, "POST", f"{base}/offers/{f['offer_id']}/accept", rider, expect=(200, 409))
            if r.status_code != 200: continue
            oid = f["order_id"]
            if assigned.setdefault(oid, rider["id"]) != rider["id"]:
                problems.append(f"DOUBLE ASSIGNMENT: {oid}")
            mine.add(oid)
            if len(mine) > rider["capacity"]:
                problems.append(f"OVER CAPACITY: {rider['id']}")
            tasks.append(asyncio.create_task(finish(c, rider, oid)))
        await asyncio.sleep(2)

async def main():
    start = time.time()
    async with httpx.AsyncClient(base_url=BASE, timeout=90) as c:
        a = (await call(c, "POST", "/api/eval/actors", json={
            "riders": N_RIDERS, "restaurants": 5, "customers": 10,
            "near": {"lat": LAT, "lng": LNG}, "rider_capacity": 2})).json()
        tasks = []
        riders = [asyncio.create_task(ride(c, r, tasks)) for r in a["riders"]]
        await asyncio.gather(*(place(c, random.choice(a["customers"]), random.choice(a["restaurants"]))
                               for _ in range(N_ORDERS)))
        print(f"{N_ORDERS} orders placed, waiting for delivery...")
        done, pending = await asyncio.wait(riders, timeout=300)
        for t in pending: t.cancel()
        for t in done:
            if t.exception(): problems.append(repr(t.exception()))
        await asyncio.gather(*tasks, return_exceptions=True)
    print(f"Delivered {len(delivered)}/{N_ORDERS} in {time.time()-start:.0f}s")
    print(f"Problems: {len(problems)}")
    for p in problems[:10]: print(" ", p)
    print("PASS" if not problems and len(delivered) == N_ORDERS else "FAIL")

asyncio.run(main())
