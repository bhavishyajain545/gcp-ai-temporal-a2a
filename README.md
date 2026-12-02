# Durable refund agents: Temporal + A2A

> **Live environment: offline.** The cluster behind this project has been cleaned up; the narrated demo and the docs show it running, and [REBUILD.md](REBUILD.md) recreates it on your own domain.

Project 5 of the AI-platform series on one shared GKE Autopilot cluster. A customer refund is a **durable Temporal
workflow** that hands work to **four A2A agents** (triage, ledger, policy, comms). Large refunds wait for a person:
a durable timer sends reminders, and an approval arrives as a signal. The refund itself is an activity that sends
heartbeats and is **idempotent on the workflow id**. You can kill the worker that is paying and the case still
finishes on the other worker, with the money moved once.

- Refund desk: `refunds.<your-domain>` (Keycloak sign-in; only `mcp-admin` can approve)
- Temporal Web UI: `temporal.<your-domain>` (Keycloak OIDC)
- Docs: https://bhavishyajain545.github.io/gcp-ai-temporal-a2a/

```
desk ──start/signal/query──▶ Temporal (frontend · history · matching · worker; Postgres persistence + visibility)
                                   │ task queue `refunds`
                         ┌─────────┴─────────┐
                      worker A            worker B          (either can die; the other continues from history)
                         │  activities: call_agent · issue_refund (heartbeat, idempotent) · record_reminder
                         ▼  A2A JSON-RPC + bearer JWT (realm role refund-orchestrator), NetworkPolicy: workers only
   triage-agent ── ledger-agent ── policy-agent ── comms-agent         (A2A 1.0 agent cards, a2a-sdk 1.4)
        │               │               │              │
   presidio /mask   MCP gateway     LLM door        LLM door        (projects 1 and 2: one identity, service-account-refund-agents)
   + LLM door       ops-db (read)   (explain only)  (reply draft)
```

## What it shows

| | |
|---|---|
| **Durable execution** | Every step's result is in Temporal's event history; a worker crash replays the history on another worker, with no lost or repeated steps |
| **Exactly-once money** | `issue_refund` writes `refunds(case_id PRIMARY KEY) … ON CONFLICT DO NOTHING`; a retry after the money moved finds the row and returns it |
| **Fast failure detection** | 8 s heartbeat timeout on the payment activity: a dead worker is noticed in seconds, not after the 3 min start-to-close |
| **Human in the loop** | Policy says `human` above $5,000; the workflow parks on `wait_condition` with a timeout (reminders), signal `decide`, deadline means deny |
| **A2A, secured** | Agent cards declare a bearer scheme; each agent checks the JWT itself (the SDK doesn't), plus a NetworkPolicy so only workers connect |
| **Rules decide, models explain** | Policy is code (window, status, threshold); the model writes the explanation and the reply, never the decision |
| **Privacy** | Customer text goes through Presidio before any model sees it; the name is put back by the workflow, never by a model |

## Layout

```
agents/          one image, AGENT=triage|ledger|policy|comms; agentkit.py (A2A server + client), platform_client.py
orchestrator/    workflows.py (RefundWorkflow), activities.py, worker.py
desk/            FastAPI: cases = workflows (visibility list, status query, decide signal), Keycloak sign-in
web/             React 19 + TypeScript + Tailwind 4 desk UI
temporal/        Helm values (chart 1.8.0, server 1.32.2, UI 2.58.1) — external Postgres, UI behind Keycloak
k8s/refunds.yaml agents ×4, workers ×2, desk, NetworkPolicy
keycloak/        realm role refund-orchestrator + clients refund-orchestrator / refund-agents / refund-desk / temporal-ui
drills/          kill-worker.sh — kill the paying worker after the money moved
e2e/             test_workflow.py (time-skipping test server), test_live.py
```

## Run

```bash
./deploy.sh            # secrets → Keycloak → databases → Temporal (helm) → images → app → tunnel (project 1)
./smoke.sh             # cards, 401/403, NetworkPolicy, pollers, both UIs
./drills/kill-worker.sh
pytest -q e2e/test_workflow.py
./teardown.sh          # project 5 only
```
