import json, os, time
from .core import orders, view

def delay_reason(o):
    age = (time.time() - o["created_at"]) / 60
    if o["status"] == "CANCELLED": return "CANCELLED"
    if o["status"] == "DELIVERED": return "COMPLETED"
    if not o["paid"]: return "AWAITING_PAYMENT"
    if o["status"] == "PLACED" and age > 5: return "RESTAURANT_NOT_ACCEPTING"
    if o["status"] == "ACCEPTED" and age > 25: return "KITCHEN_SLOW"
    if o["status"] == "READY" and not o["rider_id"] and age > 2: return "NO_RIDER_AVAILABLE"
    if o["status"] in ("READY", "PICKED_UP") and age > 45: return "RIDER_OR_TRAFFIC_DELAY"
    return "ON_TRACK"

def facts(o):
    v = view(o)
    return {"order_id": v["id"], "status": v["status"], "paid": v["paid"], "eta_seconds": v["eta_seconds"],
            "rider_assigned": bool(v["rider_id"]), "delay_reason": delay_reason(o)}

async def ask(user, question, order_id):
    mine = [o for o in orders.values() if o["customer_id"] == user["id"] or user["role"] == "admin"]
    if order_id: mine = [o for o in mine if o["id"] == order_id]
    if not mine: return {"answer": "I could not find that order on your account.", "data": None}
    target = max(mine, key=lambda o: o["created_at"])
    data = facts(target)
    answer = (f"Order {data['order_id']} is {data['status']}. Delay check: {data['delay_reason']}. "
              + (f"Estimated arrival in {data['eta_seconds']//60 + 1} min." if data["eta_seconds"] else "No ETA is available."))
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            from anthropic import AsyncAnthropic
            client = AsyncAnthropic()
            tools = [{"name": "get_order", "description": "Real status of the customer's order", "input_schema": {"type": "object", "properties": {}}}]
            args = dict(model=os.getenv("LLM_MODEL", "claude-haiku-5-5"), max_tokens=600, tools=tools,
                        system="Answer only from get_order results. Never invent a status, time or cause.")
            msgs = [{"role": "user", "content": question}]
            first = await client.messages.create(**args, messages=msgs, tool_choice={"type": "tool", "name": "get_order"})
            results = [{"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(data)} for b in first.content if b.type == "tool_use"]
            msgs += [{"role": "assistant", "content": first.content}, {"role": "user", "content": results}]
            last = await client.messages.create(**args, messages=msgs, tool_choice={"type": "none"})
            answer = "".join(b.text for b in last.content if b.type == "text") or answer
        except Exception:
            pass   # fall back to the template answer
    return {"answer": answer, "data": data}
