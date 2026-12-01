"""The four refund agents. One image, one module; AGENT selects which one this pod is (each is its own Deployment,
Service and A2A agent card).

triage  — classifies the customer's request (masked first) with model auto: category, urgency, what they want
ledger  — looks the order up through the MCP gateway (read-only SQL; no model): amount, status, age
policy  — decides by rules (amount, status, age); the model only writes the explanation; says when a human must approve
comms   — drafts the customer reply for the outcome (masked placeholders; the workflow fills in the name)
"""
from __future__ import annotations

import json
import os
import re

import agentkit
import platform_client as pc

AGENT = os.environ.get("AGENT", "triage")
PUBLIC_URL = os.environ.get("PUBLIC_URL", f"http://{AGENT}-agent.refunds.svc.cluster.local:8080")
HUMAN_ABOVE = float(os.environ.get("HUMAN_APPROVAL_ABOVE", "5000"))
WINDOW_DAYS = int(os.environ.get("REFUND_WINDOW_DAYS", "30"))


async def triage(data: dict, caller: dict) -> dict:
    masked, pii = await pc.mask(str(data.get("message", "")))
    out, usage = await pc.chat_json(
        "Classify a customer's refund request. Answer ONLY JSON: {\"category\": \"damaged|not_delivered|wrong_item|changed_mind|other\", "
        "\"urgency\": \"low|normal|high\", \"wants\": \"refund|replacement|either\", \"summary\": \"one line\"}",
        masked, model="auto")
    return {**out, "pii_masked": pii, "usage": usage}


async def ledger(data: dict, caller: dict) -> dict:
    oid = int(float(data["order_id"]))
    res = json.loads(await pc.mcp_call("ops-db_query_readonly", {
        "sql": f"SELECT id, customer_id, amount, status, floor(EXTRACT(EPOCH FROM (now() - placed_at))/86400)::int AS age_days FROM orders WHERE id = {oid}"}))
    if isinstance(res, dict) and "result" in res and isinstance(res["result"], str):
        res = json.loads(res["result"])
    rows = res.get("rows", []) if isinstance(res, dict) else res
    if not rows:
        return {"found": False, "order_id": oid}
    r = rows[0]
    return {"found": True, "order_id": oid, "amount": float(r["amount"]), "status": r["status"], "age_days": round(float(r["age_days"]), 1),
            "customer_id": r["customer_id"], "source": "ops-db via MCP gateway"}


async def policy(data: dict, caller: dict) -> dict:
    t, o = data.get("triage", {}), data.get("order", {})
    if not o.get("found"):
        decision, reason_code = "deny", "order_not_found"
    elif o["status"] == "returned":
        decision, reason_code = "deny", "already_returned"
    elif o["age_days"] > WINDOW_DAYS and t.get("category") != "damaged":
        decision, reason_code = "deny", "outside_window"
    elif o["amount"] > HUMAN_ABOVE:
        decision, reason_code = "human", "amount_above_threshold"
    else:
        decision, reason_code = "approve", "within_policy"
    amount = o.get("amount", 0.0) if decision != "deny" else 0.0
    expl, usage = await pc.chat_json(
        "You explain a refund decision to a support colleague in one or two sentences. The decision is already made by rules; "
        "do not change it. Answer ONLY JSON: {\"explanation\": \"...\"}",
        json.dumps({"decision": decision, "rule": reason_code, "order": o, "request": {k: t.get(k) for k in ("category", "wants", "summary")},
                    "policy": {"window_days": WINDOW_DAYS, "human_approval_above": HUMAN_ABOVE}}), model="gemini-3.5-flash-lite")
    return {"decision": decision, "rule": reason_code, "refund_amount": amount, "explanation": expl.get("explanation", ""), "usage": usage}


async def comms(data: dict, caller: dict) -> dict:
    out, usage = await pc.chat_json(
        "Write a short, warm customer reply (60-110 words) about a refund request. Address the customer as <PERSON>; never invent "
        "names, numbers or dates beyond the facts given. Answer ONLY JSON: {\"subject\": \"...\", \"body\": \"...\"}",
        json.dumps({**{k: data.get(k) for k in ("outcome", "refund_amount", "category", "explanation")}, "order_id": int(float(data.get("order_id", 0)))}), model="auto")
    return {**out, "usage": usage}


SPEC = {
    "triage": ("triage-agent", "Classifies a customer refund request (personal data masked by Presidio first).", ("classify", "Classify request", "category, urgency, refund or replacement"), triage),
    "ledger": ("ledger-agent", "Looks an order up in the operations database through the platform MCP gateway (read-only).", ("lookup", "Order lookup", "amount, status and age of an order"), ledger),
    "policy": ("policy-agent", "Decides a refund by policy rules and explains the decision; flags cases that need a human.", ("decide", "Refund decision", "approve, deny or human, with an explanation"), policy),
    "comms": ("comms-agent", "Drafts the customer reply for a refund outcome.", ("draft", "Customer reply", "subject and body with placeholders"), comms),
}
name, desc, skill, fn = SPEC[AGENT]
app = agentkit.serve(name, desc, skill, PUBLIC_URL, fn)
