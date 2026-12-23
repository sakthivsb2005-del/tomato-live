"""Usage: python track_check.py BASE_URL"""
import asyncio, hashlib, hmac, json, sys, time, uuid
import httpx

BASE = sys.argv[1].rstrip("/")
LAT, LNG = 12.74, 77.83
events, problems = [], []

def H(a): return {"Authorization": f"Bearer {a['token']}"}

def signed(body):
    t = int(time.time())
    sig = hmac.new(b"whsec_aiopen_r2_test", f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return {"X-Signature": f"t={t},v1={sig}"}

async def listen(c, oid, cust):
    async with c.stream("GET", f"/api/orders/{oid}/track", headers=H(cust), timeout=None) as r:
        async for line in r.aiter_lines():
            if line.startswith("data:"): events.append(json.loads(line[5:]))

async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=60) as c:
        a = (await c.post("/api/eval/actors", json={"riders": 1, "restaurants": 1, "customers": 1,
                                                    "near": {"lat": LAT, "lng": LNG}})).json()
        rider, rest, cust = a["riders"][0], a["restaurants"][0], a["customers"][0]
        o = (await c.post("/api/orders", json={"restaurant_id": rest["id"]},
                          headers=H(cust) | {"Idempotency-Key": uuid.uuid4().hex})).json()
        oid = o["id"]
        listener = asyncio.create_task(listen(c, oid, cust))
        await asyncio.sleep(1)
        body = json.dumps({"id": uuid.uuid4().hex, "type": "payment.succeeded",
                           "data": {"order_id": oid, "amount": o["total"]}}).encode()
        await c.post("/api/payments/webhook", content=body, headers=signed(body))
        for s in ("ACCEPTED", "READY"):
            await c.post(f"/api/orders/{oid}/status", json={"status": s}, headers=H(rest))
        base = f"/api/riders/{rider['id']}"
        for _ in range(20):
            offers = (await c.get(base + "/offers", headers=H(rider))).json()["offers"]
            if offers: break
            await asyncio.sleep(1)
        else:
            problems.append("no offer arrived")
            return
        await c.post(f"{base}/offers/{offers[0]['offer_id']}/accept", headers=H(rider))
        for lat in (LAT + 0.02, LAT + 0.01, LAT + 0.001):   # rider moves closer
            await c.post(base + "/location", json={"lat": lat, "lng": LNG}, headers=H(rider))
            await asyncio.sleep(1)
        for s in ("PICKED_UP", "DELIVERED"):
            await c.post(f"/api/orders/{oid}/status", json={"status": s}, headers=H(rider))
        await asyncio.wait_for(listener, 15)

asyncio.run(main())
seen = [e["status"] for e in events]
etas = [e["eta_seconds"] for e in events if e["eta_seconds"] and e["status"] == "READY"]
print("Statuses seen:", list(dict.fromkeys(seen)))
print("ETAs while rider approached:", etas)
if "DELIVERED" not in seen: problems.append("no DELIVERED event")
if not any(e["rider_location"] for e in events): problems.append("no rider location in events")
if len(etas) < 2 or etas[-1] >= etas[0]: problems.append("ETA did not shrink as rider moved closer")
print("Problems:", problems or 0)
print("PASS" if not problems else "FAIL")
