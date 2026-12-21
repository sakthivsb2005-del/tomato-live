import asyncio, logging, time
from .core import *

def expire(offer_id):
    f = offers[offer_id]
    if f["state"] != "PENDING": return
    f["state"] = "EXPIRED"
    users[f["rider_id"]]["pending"].discard(offer_id)
    o = orders[f["order_id"]]
    if o["offer_id"] == offer_id:
        o["offer_id"] = None
        dispatch_q.put_nowait(o["id"])

def dispatch(order_id):
    o = orders[order_id]
    if o["status"] != "READY" or o["rider_id"] or o["offer_id"]: return
    loop = asyncio.get_running_loop()
    r = nearest(o["pickup"], o["tried"])
    if not r:
        o["tried"].clear()                      # start another round later
        loop.call_later(2, dispatch_q.put_nowait, order_id)
        return
    fid = new_id("offer")
    offers[fid] = {"id": fid, "order_id": order_id, "rider_id": r["id"], "state": "PENDING", "expires": time.time() + OFFER_TTL}
    o["offer_id"] = fid; o["tried"].add(r["id"]); r["pending"].add(fid)
    loop.call_later(OFFER_TTL, expire, fid)

async def worker():
    while True:
        oid = await dispatch_q.get()
        try: dispatch(oid)
        except Exception: logging.exception("dispatch failed for %s", oid)

def accept(rider, offer_id):
    f = offers.get(offer_id)
    if not f or f["rider_id"] != rider["id"]: fail(404, "NOT_FOUND", "Offer not found")
    o = orders[f["order_id"]]
    if f["state"] == "ACCEPTED": return o        # safe retry
    if f["state"] == "PENDING" and time.time() >= f["expires"]: expire(offer_id)
    if f["state"] != "PENDING": fail(409, "OFFER_EXPIRED", "Offer is no longer available")
    if o["status"] != "READY" or o["rider_id"]: fail(409, "ORDER_UNAVAILABLE", "Order cannot be assigned")
    if len(rider["active"]) >= rider["capacity"]: fail(409, "CAPACITY", "Rider is full")
    f["state"] = "ACCEPTED"; rider["pending"].discard(offer_id)
    rider["active"].add(o["id"]); o.update(rider_id=rider["id"], offer_id=None)
    publish(o)
    return o
