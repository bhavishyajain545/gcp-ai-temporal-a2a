#!/usr/bin/env bash
# Refund workflow (Temporal + four A2A agents) on the shared ai-platform cluster (projects 1 and 2 must be running).
#   ./deploy.sh              # secrets -> keycloak -> db -> temporal (helm) -> images -> app -> tunnel (project 1)
#   ./deploy.sh secrets | db | temporal | images [TAG] | app | tunnel
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-full}"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
export PROJECT_ID="$(tfv project_id)" REGION="$(tfv region)" DOMAIN="$(tfv domain)"
export REGISTRY="${REGION}-docker.pkg.dev/${PROJECT_ID}/apps"
export IMAGE_TAG="$(cat .image_tag 2>/dev/null || echo v1)"
CTX="gke_${PROJECT_ID}_${REGION}_ai-platform"
P1="${P1_DIR:-../09-mcp-gateway}"
TEMPORAL_CHART_VERSION="1.8.0"
say() { printf '\n== %s\n' "$*"; }
k() { kubectl --context "$CTX" "$@"; }
secret() { printf '%s' "$SECRETS" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }

load_secrets() {
  local json new
  json="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
  new="$(printf '%s' "$json" | python3 -c '
import json, sys, secrets
d = json.load(sys.stdin)
for k in ("REFUND_ORCH_CLIENT_SECRET", "REFUND_AGENTS_CLIENT_SECRET", "REFUND_DESK_CLIENT_SECRET", "TEMPORAL_UI_CLIENT_SECRET",
          "TEMPORAL_DB_PASSWORD", "REFUNDS_DB_PASSWORD", "REFUND_DESK_SESSION_SECRET"):
    d.setdefault(k, secrets.token_urlsafe(32))
print(json.dumps(d))')"
  [ "$new" != "$json" ] && printf '%s' "$new" | gcloud secrets versions add platform-secrets --project "$PROJECT_ID" --data-file=- >/dev/null && echo "platform-secrets: added refund/temporal keys"
  SECRETS="$new"
}

secrets() {
  say "secrets + Keycloak clients"
  [ -n "${SECRETS:-}" ] || load_secrets
  for ns in temporal refunds; do k create namespace "$ns" --dry-run=client -o yaml | k apply -f - >/dev/null; done
  k label namespace refunds app.kubernetes.io/part-of=ai-platform project=temporal-a2a --overwrite >/dev/null
  k label namespace temporal app.kubernetes.io/part-of=ai-platform project=temporal-a2a --overwrite >/dev/null
  k -n temporal create secret generic temporal-db --dry-run=client -o yaml --from-literal=password="$(secret TEMPORAL_DB_PASSWORD)" | k apply -f - >/dev/null
  k -n temporal create secret generic temporal-ui-oidc --dry-run=client -o yaml \
    --from-literal=TEMPORAL_AUTH_CLIENT_SECRET="$(secret TEMPORAL_UI_CLIENT_SECRET)" | k apply -f - >/dev/null
  k -n refunds create secret generic agents-secrets --dry-run=client -o yaml \
    --from-literal=AGENTS_CLIENT_SECRET="$(secret REFUND_AGENTS_CLIENT_SECRET)" | k apply -f - >/dev/null
  k -n refunds create secret generic orchestrator-secrets --dry-run=client -o yaml \
    --from-literal=ORCH_CLIENT_SECRET="$(secret REFUND_ORCH_CLIENT_SECRET)" --from-literal=DESK_CLIENT_SECRET="$(secret REFUND_DESK_CLIENT_SECRET)" \
    --from-literal=SESSION_SECRET="$(secret REFUND_DESK_SESSION_SECRET)" \
    --from-literal=REFUNDS_DSN="postgresql://refunds:$(secret REFUNDS_DB_PASSWORD)@postgres.mcp.svc.cluster.local:5432/refunds" | k apply -f - >/dev/null
  ORCH_SECRET="$(secret REFUND_ORCH_CLIENT_SECRET)" AGENTS_SECRET="$(secret REFUND_AGENTS_CLIENT_SECRET)" \
    DESK_SECRET="$(secret REFUND_DESK_CLIENT_SECRET)" TUI_SECRET="$(secret TEMPORAL_UI_CLIENT_SECRET)" \
    KC_ADMIN_PASSWORD="$(secret KC_ADMIN_PASSWORD)" KCTX="$CTX" bash keycloak/clients.sh
}

db() {
  say "databases temporal, temporal_visibility, refunds"
  [ -n "${SECRETS:-}" ] || load_secrets
  k -n mcp exec -i postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -v ON_ERROR_STOP=1 -q \
    -v tpw="$(secret TEMPORAL_DB_PASSWORD)" -v rpw="$(secret REFUNDS_DB_PASSWORD)" -f - < sql/temporal.sql
  echo "db ready"
}

temporal() {
  say "Temporal (helm chart $TEMPORAL_CHART_VERSION) in ns temporal"
  helm upgrade --install temporal temporal --repo https://go.temporal.io/helm-charts --version "$TEMPORAL_CHART_VERSION" \
    --kube-context "$CTX" -n temporal -f temporal/values.yaml --timeout 15m --wait
  k -n temporal get pods
}

images() {
  local TAG="${1:-v$(date -u +%m%d%H%M)}"
  say "images $TAG"
  gcloud builds submit --project "$PROJECT_ID" --region "$REGION" --config cloudbuild.yaml --substitutions="_TAG=${TAG},_REGION=${REGION}" . --quiet | tail -1
  echo "$TAG" > .image_tag; export IMAGE_TAG="$TAG"
}

app() {
  say "agents + workers + desk (image $IMAGE_TAG)"
  envsubst '${REGISTRY} ${IMAGE_TAG} ${DOMAIN}' < k8s/refunds.yaml | k apply -f - >/dev/null
  for d in triage-agent ledger-agent policy-agent comms-agent worker desk; do k -n refunds rollout restart "deploy/$d" >/dev/null 2>&1 || true; done
  for d in triage-agent ledger-agent policy-agent comms-agent worker desk; do k -n refunds rollout status "deploy/$d" --timeout=5m; done
}

tunnel() { (cd "$P1" && ./deploy.sh tunnel); }

case "$MODE" in
  secrets) secrets ;;
  db) db ;;
  temporal) temporal ;;
  images) images "${2:-}" ;;
  app) app ;;
  tunnel) tunnel ;;
  full) load_secrets; secrets; db; temporal; images v1; app; tunnel ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
