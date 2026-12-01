#!/usr/bin/env bash
# Keycloak (realm mcp) for project 5, idempotent:
#   realm role  refund-orchestrator   — the only role the four A2A agents accept
#   client      refund-orchestrator   — service account used by the Temporal worker (role refund-orchestrator)
#   client      refund-agents         — service account used by the agents for the LLM door + MCP gateway (role mcp-user)
#   client      refund-desk           — sign-in for the refund desk UI
#   client      temporal-ui           — sign-in for the Temporal Web UI
# usage: ORCH_SECRET=… AGENTS_SECRET=… DESK_SECRET=… TUI_SECRET=… KC_ADMIN_PASSWORD=… DOMAIN=… [KCTX=…] ./keycloak/clients.sh
set -euo pipefail
: "${ORCH_SECRET:?}" "${AGENTS_SECRET:?}" "${DESK_SECRET:?}" "${TUI_SECRET:?}" "${KC_ADMIN_PASSWORD:?}" "${DOMAIN:?}"
KCTX="${KCTX:-$(kubectl config current-context)}"
POD="$(kubectl --context "$KCTX" -n mcp get pod -l app=keycloak -o jsonpath='{.items[0].metadata.name}')"
kc() { kubectl --context "$KCTX" -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password "$KC_ADMIN_PASSWORD" >/dev/null
kc get roles/refund-orchestrator -r mcp >/dev/null 2>&1 || kc create roles -r mcp -s name=refund-orchestrator \
  -s 'description=May call the refund A2A agents (held only by the Temporal worker service account)' >/dev/null

client() {  # client <clientId> <secret> <serviceAccount true|false> <standardFlow true|false> <redirect-host or ""> <description>
  local cid="$1" sec="$2" sa="$3" std="$4" host="$5" desc="$6" id redir=()
  [ -n "$host" ] && redir=(-s "redirectUris=[\"https://${host}/*\"]" -s "webOrigins=[\"https://${host}\"]")
  id="$(kc get clients -r mcp -q clientId="$cid" --fields id --format csv --noquotes | tr -d '\r' | head -1)"
  if [ -z "$id" ]; then
    kc create clients -r mcp -s clientId="$cid" -s enabled=true -s publicClient=false -s "secret=$sec" -s serviceAccountsEnabled="$sa" \
      -s standardFlowEnabled="$std" -s directAccessGrantsEnabled=false -s fullScopeAllowed=true -s "description=$desc" "${redir[@]}" >/dev/null
    echo "client $cid created"
  else
    kc update "clients/$id" -r mcp -s "secret=$sec" "${redir[@]}" >/dev/null
    echo "client $cid exists (secret refreshed)"
  fi
}
client refund-orchestrator "$ORCH_SECRET" true false "" "Temporal worker of the refund workflow: calls the A2A agents"
client refund-agents "$AGENTS_SECRET" true false "" "The four refund A2A agents: models via the LLM door, tools via the MCP gateway"
client refund-desk "$DESK_SECRET" false true "refunds.${DOMAIN}" "Refund desk UI sign-in"
client temporal-ui "$TUI_SECRET" false true "temporal.${DOMAIN}" "Temporal Web UI sign-in"

for r in default-roles-mcp refund-orchestrator; do kc add-roles -r mcp --uusername service-account-refund-orchestrator --rolename "$r" >/dev/null 2>&1 || true; done
for r in default-roles-mcp mcp-user; do kc add-roles -r mcp --uusername service-account-refund-agents --rolename "$r" >/dev/null 2>&1 || true; done
for u in refund-orchestrator refund-agents; do
  echo "service-account-$u: $(kc get-roles -r mcp --uusername "service-account-$u" --effective --fields name --format csv --noquotes | tr -d '\r' | grep -E 'mcp-|refund' | tr '\n' ' ')"
done
