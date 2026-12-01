# Rebuild

```bash
# 0. projects 1 and 2 running (cluster, Keycloak realm mcp, Postgres postgres-0 in ns mcp, tunnel, MCP gateway with
#    ops-db_query_readonly, LLM door + presidio-guard /mask). This repo next to ../09-mcp-gateway.
#    WSL: helm, kubectl (gke-gcloud-auth-plugin on PATH), envsubst, python3, gcloud.
./deploy.sh              # secrets → Keycloak (role + 4 clients) → databases → Temporal (helm) → images → app → tunnel
./smoke.sh               # 11 checks
./drills/kill-worker.sh  # kill the paying worker after the money moved; PASS = completed, one refund row
pytest -q e2e            # time-skipping workflow tests + live checks
```

## Gotchas

- **Temporal frontend hairpin.** The frontend calls itself (operator API, namespace lookups for search attributes)
  through `publicClient.hostPort`. Through its own ClusterIP Service that call timed out (20 s `dial tcp … i/o
  timeout`) on this Autopilot cluster: workers were fine, but the Web UI signed in and then rendered a blank page while
  `search-attributes` hung. `server.publicClientHostPort: temporal-frontend-headless:7233` resolves to the pod IP.
- **Helm vs `kubectl set image`.** Helm 4 applies server-side; a field changed with `kubectl set image` belongs to
  another manager and the next upgrade fails with a conflict. `helm upgrade … --force-conflicts` takes it back.
- **No bundled databases in chart 1.x.** Pre-create `temporal` and `temporal_visibility` owned by role `temporal`
  (`sql/temporal.sql`, `createDatabase: false`); the chart's schema job runs `setup-schema` + `update-schema`.
  Plugin `postgres12_pgx` works with Postgres 17. `numHistoryShards` (64) can never change after the first install.
- **`temporalio/auto-setup` is deprecated** (last tag 1.29.x); use the chart (server 1.32.2, admin-tools, UI 2.58.1).
- **Web UI sign-in.** OIDC against Keycloak needs an `email` claim (else a login loop); with
  `TEMPORAL_AUTH_REDIRECT_TO_PROVIDER=true` the UI skips its own "Continue to SSO" page. The UI login protects the UI
  only; the frontend's gRPC port is in-cluster (no tunnel route).
- **A2A SDK 1.x changed shape.** Protobuf types (`a2a.types`), `AgentInterface` instead of a top-level `url`,
  `create_agent_card_routes` + `create_jsonrpc_routes` (the Starlette/FastAPI app classes are gone), JSON-RPC method
  `SendMessage`, card at `/.well-known/agent-card.json`. Data parts are `google.protobuf.Struct`: numbers come back as
  doubles (cast ids to int).
- **A2A auth is yours to enforce.** The card declares a bearer scheme; the SDK does not verify it. `agentkit.serve`
  checks the JWT (JWKS, audience, issuer) and the realm role `refund-orchestrator`; a NetworkPolicy admits only the
  worker pods. The agents use a different identity (`refund-agents`, mcp-user) for the platform, so an agent cannot
  call another agent.
- **The gateway masks results.** A float like `2.00117…` came back as `2.**** **** **** 8889` (credit-card pattern);
  the ledger returns `age_days` as an integer.
- **Idempotency is tested where it matters.** Killing the worker before the refund row is written only proves a
  retry. The drill waits for the row, then force-deletes the pod that wrote it; the retry on the other worker must
  find the row (`payment_attempts`: `money moved, confirming` → `already refunded`) and the workflow must complete
  with exactly one row.
- **Heartbeat timeout decides recovery time.** 8 s heartbeat timeout (heartbeats every 2 s) vs a 3 min
  start-to-close: a dead worker is noticed in seconds. Recovery measured at ~20 s including the retry backoff and the
  comms call.
- **WSL kubectl** needs `gke-gcloud-auth-plugin`; a two-line wrapper in `~/bin` that execs the Windows
  `gke-gcloud-auth-plugin.exe` works, with `CLOUDSDK_CONFIG` pointing at the Windows gcloud config.
- **Line endings.** Scripts edited on Windows with Python's text mode get CRLF (`/usr/bin/env: 'bash\r'`); write with
  `newline=''`.
