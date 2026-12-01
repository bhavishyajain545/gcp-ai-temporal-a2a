#!/usr/bin/env bash
# Smoke checks for project 5 (run after ./deploy.sh). Each line prints PASS/FAIL; exit code = number of failures.
set -uo pipefail
PY="${PY:-$(command -v python3 || command -v python)}"
cd "$(dirname "$0")"
DOMAIN="${DOMAIN:-jainosoft.com}"
KCTX="${KCTX:-gke_bj-ai-platform_us-central1_ai-platform}"
k() { kubectl --context "$KCTX" "$@"; }
FAIL=0
check() { if eval "$2" >/dev/null 2>&1 || { sleep 3; eval "$2" >/dev/null 2>&1; }; then echo "PASS  $1"; else echo "FAIL  $1"; FAIL=$((FAIL+1)); fi; }
TOOLS="$(k -n temporal get pod -l app.kubernetes.io/component=admintools -o jsonpath='{.items[0].metadata.name}')"
W="$(k -n refunds get pod -l app=worker -o jsonpath='{.items[0].metadata.name}')"
inpod() { k -n refunds exec "$W" -- python -c "$1"; }

check "temporal: namespace refunds exists" "k -n temporal exec $TOOLS -- temporal operator namespace describe --namespace refunds"
check "temporal: 2 workers polling task queue refunds" \
  "[ \$(k -n temporal exec $TOOLS -- temporal task-queue describe --namespace refunds --task-queue refunds -o json | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print(len({p[\"identity\"] for p in (d.get(\"pollers\") or [])}))') -ge 2 ]"
for a in triage ledger policy comms; do
  check "a2a: $a-agent serves its agent card" \
    "inpod \"import httpx; c=httpx.get('http://$a-agent.refunds.svc.cluster.local:8080/.well-known/agent-card.json').json(); assert c['name']=='$a-agent' and c['securitySchemes']\""
done
check "a2a: an agent refuses a call without a token (401)" \
  "inpod \"import httpx; r=httpx.post('http://policy-agent.refunds.svc.cluster.local:8080/a2a', json={}); assert r.status_code==401, r.status_code\""
check "a2a: an agent refuses a token without role refund-orchestrator (403)" \
  "T=\$(k -n refunds exec deploy/triage-agent -- python -c 'import asyncio, platform_client as pc; print(asyncio.run(pc.token()))' | tr -d '\r') && \
   inpod \"import httpx; r=httpx.post('http://policy-agent.refunds.svc.cluster.local:8080/a2a', json={}, headers={'authorization': 'Bearer \$T'}); assert r.status_code==403, r.status_code\""
check "network: a pod outside the worker set cannot reach an agent" \
  "! k -n refunds exec deploy/desk -- python -c \"import httpx; httpx.get('http://ledger-agent.refunds.svc.cluster.local:8080/healthz', timeout=4)\""
check "desk: https://refunds.$DOMAIN answers" "curl -sf -o /dev/null https://refunds.$DOMAIN/api/session"
check "temporal ui: https://temporal.$DOMAIN redirects to Keycloak" \
  "curl -s -o /dev/null -w '%{http_code}' https://temporal.$DOMAIN/auth/sso | grep -qE '30[27]'"
echo "failures: $FAIL"
exit $FAIL
