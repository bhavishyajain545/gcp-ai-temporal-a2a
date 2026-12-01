"""How the agents reach the platform: one Keycloak service account (`service-account-refund-agents`, role mcp-user),
tokens minted with the client-credentials grant and refreshed before expiry; the LLM door (project 2) for models,
the MCP gateway (project 1) for tools, presidio-guard /mask (project 2) before any model sees customer text."""
from __future__ import annotations

import json
import os
import time
from typing import Any

import httpx

ISSUER_INTERNAL = os.environ.get("ISSUER_INTERNAL", "http://keycloak.mcp.svc.cluster.local:8080/realms/mcp")
CLIENT_ID = os.environ.get("AGENTS_CLIENT_ID", "refund-agents")
CLIENT_SECRET = os.environ.get("AGENTS_CLIENT_SECRET", "")
LLM_URL = os.environ.get("LLM_URL", "http://llm-gateway.llm.svc.cluster.local:4000/v1")
MCP_URL = os.environ.get("MCP_URL", "http://agentgateway.mcp.svc.cluster.local:3000/mcp")
PRESIDIO_URL = os.environ.get("PRESIDIO_URL", "http://presidio-guard.llm.svc.cluster.local:8000")

_tok = {"v": "", "exp": 0.0}


async def token() -> str:
    if time.time() > _tok["exp"] - 60:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{ISSUER_INTERNAL}/protocol/openid-connect/token",
                             data={"grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
            r.raise_for_status()
            j = r.json()
            _tok.update(v=j["access_token"], exp=time.time() + int(j.get("expires_in", 300)))
    return _tok["v"]


async def mask(text: str) -> tuple[str, dict]:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{PRESIDIO_URL}/mask", json={"messages": [{"role": "user", "content": text}]})
        r.raise_for_status()
        j = r.json()
        return j["messages"][0]["content"], j.get("pii", {})


async def chat_json(system: str, user: str, model: str = "auto") -> tuple[dict, dict]:
    """One model call through the door; the answer must be a JSON object. Returns (object, usage)."""
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(f"{LLM_URL}/chat/completions", headers={"authorization": f"Bearer {await token()}"},
                         json={"model": model, "temperature": 0.1, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    if r.status_code != 200:
        raise RuntimeError(f"LLM door HTTP {r.status_code}: {r.text[:200]}")
    d = r.json()
    text = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    s, e = text.find("{"), text.rfind("}")
    obj = json.loads(text[s:e + 1]) if s >= 0 and e > s else {"text": text}
    return obj, {"model": d.get("model"), "tokens": (d.get("usage") or {}).get("total_tokens", 0)}


async def mcp_call(tool: str, args: dict) -> str:
    """One MCP tool call (initialize → initialized → tools/call) through the gateway as the agents' identity."""
    h = {"authorization": f"Bearer {await token()}", "accept": "application/json, text/event-stream",
         "content-type": "application/json", "mcp-protocol-version": "2025-06-18"}
    async with httpx.AsyncClient(timeout=60) as c:
        async def rpc(payload: dict, sid: str | None) -> tuple[Any, str | None]:
            hh = dict(h, **({"mcp-session-id": sid} if sid else {}))
            r = await c.post(MCP_URL, json=payload, headers=hh)
            r.raise_for_status()
            sid = r.headers.get("mcp-session-id", sid)
            if not r.content or "id" not in payload:
                return None, sid
            if r.headers.get("content-type", "").startswith("text/event-stream"):
                for line in r.text.splitlines():
                    if line.startswith("data:"):
                        m = json.loads(line[5:])
                        if m.get("id") == payload["id"]:
                            return m, sid
                return None, sid
            return r.json(), sid

        _, sid = await rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "refund-agents", "version": "1"}}}, None)
        await rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
        m, _ = await rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}}, sid)
        if not m or "error" in m:
            raise RuntimeError(f"MCP {tool}: {json.dumps((m or {}).get('error'))[:200]}")
        return "\n".join(x.get("text", "") for x in m["result"].get("content", []) if isinstance(x, dict))
