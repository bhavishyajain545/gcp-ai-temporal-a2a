"""Shared plumbing for the refund agents (A2A protocol 1.0, a2a-sdk 1.x) and their callers.

Server side: `serve(card_info, handler)` builds an A2A agent from an async `handler(data: dict, caller: dict) -> dict`:
agent card at /.well-known/agent-card.json, JSON-RPC at /a2a, and a bearer-token check (Keycloak JWT, audience
`agentgateway`, realm role `refund-agent-caller`) because the SDK declares security schemes but does not enforce them.
Client side: `call_agent(url, data, token)` sends one structured message (a DataPart) and returns the agent's data.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Awaitable, Callable

import httpx
from google.protobuf import json_format, struct_pb2

from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, Message, Part, Role, SendMessageRequest

PUBLIC_ISSUER = os.environ.get("ISSUER", "https://auth.jainosoft.com/realms/mcp")
JWKS_URL = os.environ.get("JWKS_URL", "http://keycloak.mcp.svc.cluster.local:8080/realms/mcp/protocol/openid-connect/certs")
CALLER_ROLE = os.environ.get("CALLER_ROLE", "refund-orchestrator")
AUTH_DISABLED = os.environ.get("A2A_AUTH_DISABLED") == "1"  # local tests only


# ------------------------------------------------------------------ data parts
def data_part(d: dict) -> Part:
    v = struct_pb2.Value()
    json_format.ParseDict(d, v)
    return Part(data=v, media_type="application/json")


def message_with(d: dict, role: int = Role.ROLE_USER, context_id: str | None = None) -> Message:
    return Message(message_id=str(uuid.uuid4()), role=role, parts=[data_part(d)], context_id=context_id or "")


def read_data(msg: Message) -> dict:
    out: dict = {}
    for p in msg.parts:
        if p.HasField("data"):
            v = json_format.MessageToDict(p.data)
            if isinstance(v, dict):
                out.update(v)
        elif p.text:
            out.setdefault("text", p.text)
    return out


# ------------------------------------------------------------------ server
class Caller(dict):
    pass


def _verify(token: str) -> dict:
    import jwt  # PyJWT
    jwks = jwt.PyJWKClient(JWKS_URL, cache_keys=True)
    key = jwks.get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=["RS256"], audience="agentgateway", issuer=PUBLIC_ISSUER)
    roles = claims.get("realm_access", {}).get("roles", [])
    if CALLER_ROLE not in roles:
        raise PermissionError(f"caller lacks realm role {CALLER_ROLE}")
    return {"sub": claims.get("sub"), "name": claims.get("preferred_username") or claims.get("azp"), "roles": roles}


def serve(name: str, description: str, skill: tuple[str, str, str], public_url: str,
          handler: Callable[[dict, dict], Awaitable[dict]]):
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    from a2a.server.agent_execution import AgentExecutor, RequestContext
    from a2a.server.events import EventQueue
    from a2a.server.request_handlers import DefaultRequestHandler
    from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
    from a2a.server.tasks import InMemoryTaskStore

    card = AgentCard(
        name=name, description=description, version="1.0.0",
        supported_interfaces=[AgentInterface(url=public_url.rstrip("/") + "/a2a", protocol_binding="JSONRPC", protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["application/json"], default_output_modes=["application/json"],
        skills=[AgentSkill(id=skill[0], name=skill[1], description=skill[2], tags=["refunds"])],
    )
    try:  # declare the bearer scheme in the card (enforced by the middleware below)
        json_format.ParseDict({"securitySchemes": {"keycloak": {"httpAuthSecurityScheme": {"scheme": "Bearer", "bearerFormat": "JWT",
                               "description": f"Keycloak realm mcp; caller needs realm role {CALLER_ROLE}"}}},
                               "securityRequirements": [{"schemes": {"keycloak": {}}}]}, card, ignore_unknown_fields=True)
    except Exception:
        pass

    class Executor(AgentExecutor):
        async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
            data = read_data(context.message) if context.message else {}
            caller = (context.call_context.state.get("caller") if context.call_context else None) or {}
            t0 = time.perf_counter()
            try:
                out = await handler(data, caller)
            except Exception as exc:  # the caller (a Temporal activity) decides about retries
                out = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
            out.setdefault("agent", name)
            out["ms"] = round((time.perf_counter() - t0) * 1000)
            await event_queue.enqueue_event(message_with(out, role=Role.ROLE_AGENT, context_id=context.context_id))

        async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
            raise NotImplementedError

    rh = DefaultRequestHandler(agent_executor=Executor(), task_store=InMemoryTaskStore(), agent_card=card)
    app = FastAPI(title=name)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path == "/a2a" and not AUTH_DISABLED:
            h = request.headers.get("authorization", "")
            if not h.lower().startswith("bearer "):
                return JSONResponse({"error": "bearer token required"}, status_code=401, headers={"www-authenticate": "Bearer"})
            try:
                request.state.caller = _verify(h[7:])
            except Exception as exc:
                return JSONResponse({"error": f"forbidden: {str(exc)[:200]}"}, status_code=403)
        return await call_next(request)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "agent": name}

    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card), jsonrpc_routes=create_jsonrpc_routes(rh, rpc_url="/a2a"))
    return app


# ------------------------------------------------------------------ client
async def call_agent(base_url: str, data: dict, token: str | None, timeout: float = 120) -> dict:
    """Send one data message over A2A JSON-RPC and return the agent's data (the final Message, or a completed Task's)."""
    from a2a.client import ClientConfig, ClientFactory
    headers = {"authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(timeout=timeout, headers=headers) as http:
        client = await ClientFactory(ClientConfig(streaming=False, httpx_client=http)).create_from_url(base_url)
        try:
            async for resp in client.send_message(SendMessageRequest(message=message_with(data))):
                if resp.HasField("message"):
                    return read_data(resp.message)
                if resp.HasField("task"):
                    t = resp.task
                    if t.status.HasField("message"):
                        return read_data(t.status.message)
        finally:
            await client.close()
    raise RuntimeError(f"no answer from {base_url}")
