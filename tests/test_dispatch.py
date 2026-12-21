import os, time
os.environ["EVAL_MODE"] = "1"
from fastapi.testclient import TestClient
from app.main import app
from app.core import orders

def H(a): return {"Authorization": f"Bearer {a['token']}"}

def test_capacity_and_double_accept():
    with TestClient(app) as c:
        a = c.post("/api/eval/actors", json={"riders": 1, "restaurants": 1, "customers": 1, "near": {"lat": 12.7, "lng": 77.8}}).json()
        rider, rest, cust = a["riders"][0], a["restaurants"][0], a["customers"][0]
        for i in range(5):
            oid = c.post("/api/orders", json={"restaurant_id": rest["id"]}, headers=H(cust) | {"Idempotency-Key": str(i)}).json()["id"]
            orders[oid]["paid"] = True
            for s in ("ACCEPTED", "READY"):
                assert c.post(f"/api/orders/{oid}/status", json={"status": s}, headers=H(rest)).status_code == 200
        time.sleep(.3)
        url = f"/api/riders/{rider['id']}/offers"
        offs = c.get(url, headers=H(rider)).json()["offers"]
        assert len(offs) == 2
        for f in offs + offs:
            assert c.post(f"{url}/{f['offer_id']}/accept", headers=H(rider)).status_code == 200
        assert sum(o["rider_id"] == rider["id"] for o in orders.values()) == 2
