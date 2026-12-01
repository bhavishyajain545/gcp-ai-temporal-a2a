"""Activities: the only place with side effects. A2A calls to the agents (as `service-account-refund-orchestrator`),
the refund itself (idempotent on the workflow id, heartbeating through a slow payment provider), reminders."""
from __future__ import annotations

import asyncio
import os
import socket
import time

import httpx
import psycopg
from temporalio import activity

import agentkit

ISSUER_INTERNAL = os.environ.get("ISSUER_INTERNAL", "http://keycloak.mcp.svc.cluster.local:8080/realms/mcp")
CLIENT_ID = os.environ.get("ORCH_CLIENT_ID", "refund-orchestrator")
CLIENT_SECRET = os.environ.get("ORCH_CLIENT_SECRET", "")
DSN = os.environ.get("REFUNDS_DSN", "")
AGENTS = {a: os.environ.get(f"{a.upper()}_AGENT_URL", f"http://{a}-agent.refunds.svc.cluster.local:8080") for a in ("triage", "ledger", "policy", "comms")}
_tok = {"v": "", "exp": 0.0}

SCHEMA = """
CREATE TABLE IF NOT EXISTS refunds (case_id text PRIMARY KEY, order_id int NOT NULL, amount numeric(10,2) NOT NULL,
  issued_at timestamptz NOT NULL DEFAULT now(), worker text NOT NULL, attempt int NOT NULL);
CREATE TABLE IF NOT EXISTS payment_attempts (id bigserial PRIMARY KEY, case_id text NOT NULL, attempt int NOT NULL,
  worker text NOT NULL, started_at timestamptz NOT NULL DEFAULT now(), outcome text);
CREATE TABLE IF NOT EXISTS reminders (id bigserial PRIMARY KEY, case_id text NOT NULL, n int NOT NULL, at timestamptz NOT NULL DEFAULT now());
"""


async def _token() -> str:
    if time.time() > _tok["exp"] - 60:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{ISSUER_INTERNAL}/protocol/openid-connect/token",
                             data={"grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
            r.raise_for_status()
            j = r.json()
            _tok.update(v=j["access_token"], exp=time.time() + int(j.get("expires_in", 300)))
    return _tok["v"]


async def ensure_schema() -> None:
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        await c.execute(SCHEMA)


@activity.defn
async def call_agent(agent: str, data: dict) -> dict:
    """One A2A message to an agent; transport errors raise (Temporal retries), agent errors come back as data."""
    return await agentkit.call_agent(AGENTS[agent], data, await _token())


@activity.defn
async def issue_refund(case_id: str, order_id: int, amount: float, payment_seconds: float) -> dict:
    """The payment provider is slow (payment_seconds) and the worker may die meanwhile. The heartbeat lets Temporal
    notice within seconds and retry on another worker; the refund row is keyed on the workflow id, so a retry after
    the money moved finds it and returns it instead of paying twice."""
    info = activity.info()
    worker = os.environ.get("HOSTNAME", socket.gethostname())
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        done = await (await c.execute("SELECT amount, worker, attempt, issued_at FROM refunds WHERE case_id=%s", (case_id,))).fetchone()
        if done:
            await c.execute("INSERT INTO payment_attempts (case_id, attempt, worker, outcome) VALUES (%s,%s,%s,'already refunded')", (case_id, info.attempt, worker))
            return {"amount": float(done[0]), "worker": done[1], "attempt": done[2], "idempotent_replay": True, "checked_by": worker,
                    "checked_on_attempt": info.attempt}
        await c.execute("INSERT INTO payment_attempts (case_id, attempt, worker, outcome) VALUES (%s,%s,%s,'started')", (case_id, info.attempt, worker))
        steps = max(2, int(payment_seconds / 2))
        row = None
        for i in range(steps):
            activity.heartbeat({"progress": f"{i + 1}/{steps}", "worker": worker})
            if i == steps // 2:
                # the money moves here (provider accepted the transfer) — the rest is the provider's confirmation.
                # A worker that dies after this line leaves a refund row behind; the retry must find it, not pay again.
                row = await (await c.execute(
                    "INSERT INTO refunds (case_id, order_id, amount, worker, attempt) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT (case_id) DO NOTHING RETURNING amount", (case_id, int(order_id), amount, worker, info.attempt))).fetchone()
                await c.execute("UPDATE payment_attempts SET outcome=%s WHERE case_id=%s AND attempt=%s AND worker=%s",
                                ("money moved, confirming" if row else "conflict: already refunded", case_id, info.attempt, worker))
            await asyncio.sleep(2)
        await c.execute("UPDATE payment_attempts SET outcome=%s WHERE case_id=%s AND attempt=%s AND worker=%s",
                        ("refunded" if row else "conflict: already refunded", case_id, info.attempt, worker))
        return {"amount": amount, "worker": worker, "attempt": info.attempt, "idempotent_replay": not row}


@activity.defn
async def record_reminder(case_id: str, n: int) -> None:
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        await c.execute("INSERT INTO reminders (case_id, n) VALUES (%s,%s)", (case_id, n))
