#!/usr/bin/env bash
# Drill: kill the worker that is in the middle of paying a refund — after the money moved, before it reported back.
#   1. start a RefundWorkflow for a small damaged order (auto-approved by policy; payment provider takes PAY_S seconds)
#   2. wait until the refund row exists (the money moved) and note which worker pod wrote it
#   3. force-delete that pod (no graceful shutdown: like a node dying)
#   4. Temporal notices the missed heartbeats, retries the activity on the other worker; the retry finds the row
#   5. assert: workflow completed, exactly ONE refund row, the retry recorded "already refunded"
# usage: ./drills/kill-worker.sh [ORDER_ID]      (KCTX=… to pick the kube context)
set -euo pipefail
PY="${PY:-$(command -v python3 || command -v python)}"
ORDER="${1:-81}"
PAY_S="${PAY_S:-24}"
KCTX="${KCTX:-gke_bj-ai-platform_us-central1_ai-platform}"
k() { kubectl --context "$KCTX" "$@"; }
TOOLS="$(k -n temporal get pod -l app.kubernetes.io/component=admintools -o jsonpath='{.items[0].metadata.name}')"
tctl() { k -n temporal exec "$TOOLS" -- temporal --namespace refunds "$@"; }
sql() { k -n mcp exec postgres-0 -- psql -U postgres -d refunds -tAc "$1"; }
WID="refund-${ORDER}-drill$(date +%H%M%S)"
t0=$(date +%s)
el() { echo "$(( $(date +%s) - t0 ))s"; }

echo "[$(el)] start $WID (order $ORDER, payment provider ${PAY_S}s)"
tctl workflow start --type RefundWorkflow --task-queue refunds --workflow-id "$WID" \
  --input "{\"order_id\": $ORDER, \"name\": \"Asha Rao\", \"message\": \"Order $ORDER arrived damaged, the screen is cracked. Refund please.\", \"config\": {\"payment_seconds\": $PAY_S}}" >/dev/null

echo "[$(el)] waiting for the money to move…"
for _ in $(seq 1 120); do
  W="$(sql "SELECT worker FROM refunds WHERE case_id='$WID'" | tr -d '\r')"
  [ -n "$W" ] && break
  sleep 1
done
[ -n "$W" ] || { echo "no refund row after 120 s"; exit 1; }
echo "[$(el)] refund row written by $W — killing it now (force, no grace)"
k -n refunds delete pod "$W" --grace-period=0 --force 2>&1 | grep -v "^Warning" || true

echo "[$(el)] waiting for Temporal to retry on the surviving worker…"
for _ in $(seq 1 120); do
  ST="$(tctl workflow describe --workflow-id "$WID" -o json 2>/dev/null | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["workflowExecutionInfo"]["status"])' 2>/dev/null || true)"
  [ "$ST" = "WORKFLOW_EXECUTION_STATUS_COMPLETED" ] && break
  sleep 2
done
echo "[$(el)] workflow status: $ST"
echo "--- payment attempts"
sql "SELECT attempt, worker, outcome FROM payment_attempts WHERE case_id='$WID' ORDER BY id"
echo "--- refund rows"
N="$(sql "SELECT count(*) FROM refunds WHERE case_id='$WID'" | tr -d '\r')"
sql "SELECT amount, worker, attempt FROM refunds WHERE case_id='$WID'"
echo "--- activity history"
tctl workflow show --workflow-id "$WID" -o json | "$PY" -c '
import json, sys
for e in json.load(sys.stdin)["events"]:
    t = e["eventType"]
    if "ACTIVITY_TASK_STARTED" in t: print(e["eventId"], t, "attempt", e["activityTaskStartedEventAttributes"].get("attempt"), e["activityTaskStartedEventAttributes"].get("identity"))
    elif "TIMED_OUT" in t:
        a = next((v for k, v in e.items() if k.endswith("TimedOutEventAttributes")), {})
        print(e["eventId"], t, (a.get("failure") or {}).get("message") or a.get("timeoutType", ""))
    elif "COMPLETED" in t and "ACTIVITY" in t: print(e["eventId"], t)
'
REPLAY="$(sql "SELECT count(*) FROM payment_attempts WHERE case_id='$WID' AND outcome='already refunded'" | tr -d '\r')"
if [ "$ST" = "WORKFLOW_EXECUTION_STATUS_COMPLETED" ] && [ "$N" = "1" ] && [ "$REPLAY" -ge 1 ]; then
  echo "PASS: worker killed mid-payment; workflow completed on the other worker; exactly one refund ($(el) total)"
else
  echo "FAIL: status=$ST refunds=$N replays=$REPLAY"; exit 1
fi
