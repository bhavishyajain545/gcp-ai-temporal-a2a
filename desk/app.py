"""refund desk: open refund cases, watch them, approve or deny the ones policy hands to a person.

The desk holds no case state of its own: a case IS a Temporal workflow (id `refund-<order>-<suffix>`). The list comes
from Temporal visibility, the detail from the workflow's `status` query, a decision is a `decide` signal.
The refunds table (written only by the worker's idempotent activity) is shown next to it as the money ledger.

POST /api/cases               open a case (any signed-in user)
GET  /api/cases               recent cases (visibility + query)
GET  /api/cases/{id}          detail: workflow state, steps, refund rows, payment attempts, reminders
POST /api/cases/{id}/decision {approve, note}  — mcp-admin only (a signal)
GET  /api/workers             pollers on task queue `refunds` (who is alive)
"""
from __future__ import annotations

import base64
import json
import os
import secrets
from datetime import datetime, timezone
from typing import Any

import psycopg
from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy

ISSUER = os.environ["ISSUER"]
CLIENT_ID = os.environ.get("CLIENT_ID", "refund-desk")
CLIENT_SECRET = os.environ["DESK_CLIENT_SECRET"]
PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://localhost:8080")
TEMPORAL = os.environ.get("TEMPORAL_ADDRESS", "temporal-frontend.temporal.svc.cluster.local:7233")
NAMESPACE = os.environ.get("TEMPORAL_NAMESPACE", "refunds")
TEMPORAL_UI = os.environ.get("TEMPORAL_UI", "")
DSN = os.environ["REFUNDS_DSN"]
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

app = FastAPI(title="refund-desk")
app.add_middleware(SessionMiddleware, secret_key=os.environ["SESSION_SECRET"], https_only=PUBLIC_URL.startswith("https"), same_site="lax")
if os.path.isdir(os.path.join(STATIC, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(STATIC, "assets")), name="assets")
oauth = OAuth()
oauth.register("keycloak", client_id=CLIENT_ID, client_secret=CLIENT_SECRET, server_metadata_url=f"{ISSUER}/.well-known/openid-configuration",
               client_kwargs={"scope": "openid profile email"})
_client: dict[str, Client] = {}


async def temporal() -> Client:
    if "c" not in _client:
        _client["c"] = await Client.connect(TEMPORAL, namespace=NAMESPACE)
    return _client["c"]


# ---------------------------------------------------------------- auth
def require(request: Request, admin: bool = False) -> dict:
    u = request.session.get("user")
    if not u:
        raise HTTPException(401, "sign in")
    if admin and "mcp-admin" not in u.get("roles", []):
        raise HTTPException(403, "only an mcp-admin can decide a refund")
    return u


@app.get("/login")
async def login(request: Request):
    return await oauth.keycloak.authorize_redirect(request, f"{PUBLIC_URL}/auth/callback")


@app.get("/auth/callback")
async def callback(request: Request):
    tok = await oauth.keycloak.authorize_access_token(request)
    p = tok["access_token"].split(".")[1]
    p += "=" * (-len(p) % 4)
    claims = json.loads(base64.urlsafe_b64decode(p))
    info = tok.get("userinfo") or {}
    request.session["user"] = {"name": info.get("preferred_username", "?"), "email": info.get("email", ""),
                               "roles": sorted(r for r in claims.get("realm_access", {}).get("roles", []) if r.startswith("mcp-"))}
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@app.get("/health")
async def health():
    await temporal()
    return {"ok": True}


@app.get("/api/session")
def session(request: Request):
    return {"user": request.session.get("user"), "temporal_ui": TEMPORAL_UI, "namespace": NAMESPACE}


# ---------------------------------------------------------------- cases
def _iso(d: datetime | None) -> str | None:
    return d.astimezone(timezone.utc).isoformat() if d else None


@app.post("/api/cases")
async def open_case(request: Request):
    u = require(request)
    b = await request.json()
    try:
        order_id = int(b["order_id"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(400, "order_id (number) required")
    message = str(b.get("message", "")).strip()[:2000]
    if not message:
        raise HTTPException(400, "message required")
    cfg = {"payment_seconds": float(b.get("payment_seconds", 20)), "remind_minutes": float(b.get("remind_minutes", 60)),
           "approval_hours": float(b.get("approval_hours", 72))}
    wid = f"refund-{order_id}-{secrets.token_hex(3)}"
    c = await temporal()
    await c.start_workflow("RefundWorkflow", {"order_id": order_id, "name": str(b.get("name", ""))[:80], "message": message,
                                              "opened_by": u["name"], "config": cfg},
                           id=wid, task_queue="refunds", id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                           memo={"order_id": order_id, "opened_by": u["name"]})
    return {"id": wid}


@app.get("/api/cases")
async def list_cases(request: Request):
    require(request)
    c = await temporal()
    out = []
    async for w in c.list_workflows("WorkflowType = 'RefundWorkflow'", limit=25):
        item = {"id": w.id, "status": w.status.name if w.status else "?", "started": _iso(w.start_time), "closed": _iso(w.close_time)}
        try:
            memo = await w.memo()
            item["order_id"] = memo.get("order_id")
        except Exception:
            pass
        if w.status == WorkflowExecutionStatus.RUNNING:
            try:
                s = await c.get_workflow_handle(w.id).query("status")
                item["stage"] = s["stage"]
            except Exception:
                item["stage"] = "?"
        else:
            item["stage"] = "done" if w.status == WorkflowExecutionStatus.COMPLETED else w.status.name.lower()
        out.append(item)
    return {"cases": out}


async def _rows(sql: str, args: tuple) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(DSN) as conn:
        cur = await conn.execute(sql, args)
        cols = [d.name for d in cur.description]
        return [{k: (v.isoformat() if isinstance(v, datetime) else float(v) if k == "amount" else v) for k, v in zip(cols, r)}
                for r in await cur.fetchall()]


@app.get("/api/cases/{wid}")
async def case(request: Request, wid: str):
    require(request)
    c = await temporal()
    h = c.get_workflow_handle(wid)
    try:
        d = await h.describe()
    except Exception:
        raise HTTPException(404, "no such case")
    try:
        state = await h.query("status")
    except Exception as exc:
        state = {"stage": "?", "steps": [], "error": str(exc)[:200]}
    history = []
    async for e in h.fetch_history_events():
        kind = e.WhichOneof("attributes") or ""
        if kind.endswith("_event_attributes"):
            kind = kind[: -len("_event_attributes")]
        if kind in ("workflow_task_scheduled", "workflow_task_started", "workflow_task_completed"):
            continue
        row: dict[str, Any] = {"id": e.event_id, "at": e.event_time.ToDatetime(tzinfo=timezone.utc).isoformat(), "type": kind}
        if kind == "activity_task_scheduled":
            row["activity"] = e.activity_task_scheduled_event_attributes.activity_type.name
        elif kind == "activity_task_started":
            a = e.activity_task_started_event_attributes
            row.update(attempt=a.attempt, worker=a.identity)
        elif kind == "activity_task_timed_out":
            row["timeout"] = e.activity_task_timed_out_event_attributes.failure.message
        elif kind == "workflow_execution_signaled":
            row["signal"] = e.workflow_execution_signaled_event_attributes.signal_name
        history.append(row)
    return {"id": wid, "status": d.status.name if d.status else "?", "started": _iso(d.start_time), "closed": _iso(d.close_time),
            "state": state, "history": history[-80:],
            "refunds": await _rows("SELECT case_id, order_id, amount, issued_at, worker, attempt FROM refunds WHERE case_id=%s", (wid,)),
            "attempts": await _rows("SELECT attempt, worker, started_at, outcome FROM payment_attempts WHERE case_id=%s ORDER BY id", (wid,)),
            "temporal_ui": f"{TEMPORAL_UI}/namespaces/{NAMESPACE}/workflows/{wid}" if TEMPORAL_UI else ""}


@app.post("/api/cases/{wid}/decision")
async def decision(request: Request, wid: str):
    u = require(request, admin=True)
    b = await request.json()
    h = (await temporal()).get_workflow_handle(wid)
    state = await h.query("status")
    if state.get("stage") != "awaiting_approval":
        raise HTTPException(409, f"case is at stage {state.get('stage')}, not awaiting approval")
    await h.signal("decide", {"approve": bool(b.get("approve")), "by": u["name"], "note": str(b.get("note", ""))[:300],
                              "at": datetime.now(timezone.utc).isoformat()})
    return {"ok": True}


@app.get("/api/workers")
async def workers(request: Request):
    require(request)
    c = await temporal()
    out = {}
    for t, name in ((TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW, "workflow"), (TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY, "activity")):
        r = await c.workflow_service.describe_task_queue(DescribeTaskQueueRequest(namespace=NAMESPACE, task_queue=TaskQueue(name="refunds"), task_queue_type=t))
        out[name] = sorted({p.identity for p in r.pollers})
    return out


@app.get("/{path:path}")
def spa(path: str):
    return FileResponse(os.path.join(STATIC, "index.html"))
