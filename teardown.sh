#!/usr/bin/env bash
# Remove project 5 from the shared cluster: refunds namespace, Temporal (helm + namespace), Keycloak clients,
# databases. Projects 1-4 stay. The tunnel hostnames stay in project 1 (they 404 once the services are gone).
#   ./teardown.sh            # asks first
set -euo pipefail
cd "$(dirname "$0")"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
PROJECT_ID="$(tfv project_id)"; REGION="$(tfv region)"
CTX="gke_${PROJECT_ID}_${REGION}_ai-platform"
k() { kubectl --context "$CTX" "$@"; }
read -r -p "Delete namespaces refunds + temporal, the Keycloak clients and the temporal/refunds databases? [y/N] " a
[ "$a" = "y" ] || exit 0
SECRETS="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
secret() { printf '%s' "$SECRETS" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }
k delete namespace refunds --ignore-not-found --wait=true
helm uninstall temporal --kube-context "$CTX" -n temporal 2>/dev/null || true
k delete namespace temporal --ignore-not-found --wait=true
POD="$(k -n mcp get pod -l app=keycloak -o jsonpath='{.items[0].metadata.name}')"
kc() { k -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password "$(secret KC_ADMIN_PASSWORD)" >/dev/null
for c in refund-orchestrator refund-agents refund-desk temporal-ui; do
  id="$(kc get clients -r mcp -q clientId="$c" --fields id --format csv --noquotes | tr -d '\r' | head -1)"
  [ -n "$id" ] && kc delete "clients/$id" -r mcp && echo "client $c deleted"
done
kc delete roles/refund-orchestrator -r mcp 2>/dev/null || true
for d in refunds temporal_visibility temporal; do
  k -n mcp exec postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -qc "DROP DATABASE IF EXISTS $d WITH (FORCE)"
done
k -n mcp exec postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -qc "DROP ROLE IF EXISTS refunds; DROP ROLE IF EXISTS temporal"
echo "project 5 removed"
