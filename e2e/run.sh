#!/usr/bin/env bash
# End-to-end test on kind:
#   1. create a kind cluster,
#   2. install Argo CD from bootstrap/argocd and apply bootstrap/root, which
#      points at the PUBLIC GitHub repo (branch main), not the local checkout,
#   3. wait until the platform, the team namespaces and the dev app are
#      Synced and Healthy,
#   4. check behaviour, not just status: HTTPS through ingress-nginx with a
#      cert from the internal CA, the secret value delivered by External
#      Secrets, Kyverno rejecting a bad pod, and cross-team traffic blocked.
#
# Env: KEEP_CLUSTER=1 leaves the cluster running. EXPECTED_REVISION=<sha>
# also asserts that Argo CD synced exactly that commit of main.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLUSTER="gitops-blueprint"
NODE_IMAGE="kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
TIMEOUT_SECONDS="${TIMEOUT_SECONDS:-1500}"
KIND="${KIND:-kind}"
KUBECTL="${KUBECTL:-kubectl}"
KUSTOMIZE="${KUSTOMIZE:-kustomize}"

# Applications that must be Synced + Healthy. Staging and prod are deployed
# too but not waited on: prod can sit in its weekend sync window.
APPS=(
  root argocd
  cert-manager ingress-nginx metrics-server kyverno external-secrets
  cert-manager-issuers secret-stores kyverno-policies
  team-storefront team-payments
  storefront-podinfo-dev
)

log() { printf '\n== %s\n' "$*"; }
k() { "$KUBECTL" --context "kind-$CLUSTER" "$@"; }

cleanup() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then
    log "FAILED, collecting diagnostics"
    k get applications -n argocd -o wide || true
    k get applications -n argocd -o jsonpath='{range .items[*]}{.metadata.name}{": "}{.status.conditions}{" "}{.status.operationState.message}{"\n"}{end}' || true
    k get pods -A | grep -vE 'Running|Completed' || true
    k get events -A --sort-by=.lastTimestamp | tail -40 || true
  fi
  [[ -n "${PF_PID:-}" ]] && kill "$PF_PID" 2>/dev/null || true
  if [[ -z "${KEEP_CLUSTER:-}" ]]; then
    "$KIND" delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
  fi
  exit $rc
}
trap cleanup EXIT

log "create kind cluster"
"$KIND" delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true
"$KIND" create cluster --name "$CLUSTER" --image "$NODE_IMAGE" \
  --config "$ROOT/e2e/kind-config.yaml" --wait 120s

log "install Argo CD (bootstrap/argocd)"
"$KUSTOMIZE" build "$ROOT/bootstrap/argocd" | k apply --server-side --force-conflicts -f - >/dev/null
k wait --for condition=established --timeout=120s crd/applications.argoproj.io crd/appprojects.argoproj.io
k -n argocd rollout status deploy/argocd-repo-server --timeout=300s
k -n argocd rollout status deploy/argocd-applicationset-controller --timeout=300s
k -n argocd rollout status statefulset/argocd-application-controller --timeout=300s

log "apply root app (bootstrap/root)"
"$KUSTOMIZE" build "$ROOT/bootstrap/root" | k apply -f -

log "wait for applications to be Synced and Healthy (timeout ${TIMEOUT_SECONDS}s)"
deadline=$((SECONDS + TIMEOUT_SECONDS))
while true; do
  pending=()
  for app in "${APPS[@]}"; do
    state="$(k -n argocd get application "$app" \
      -o jsonpath='{.status.sync.status}/{.status.health.status}' 2>/dev/null || true)"
    [[ "$state" == "Synced/Healthy" ]] || pending+=("$app=${state:-absent}")
  done
  if [[ ${#pending[@]} -eq 0 ]]; then
    echo "all ${#APPS[@]} applications Synced/Healthy after ${SECONDS}s"
    break
  fi
  if (( SECONDS > deadline )); then
    echo "timed out; still pending: ${pending[*]}" >&2
    exit 1
  fi
  echo "[${SECONDS}s] pending: ${pending[*]}"
  sleep 20
done

if [[ -n "${EXPECTED_REVISION:-}" ]]; then
  log "check root synced commit $EXPECTED_REVISION"
  synced="$(k -n argocd get application root -o jsonpath='{.status.sync.revision}')"
  if [[ "$synced" != "$EXPECTED_REVISION" ]]; then
    echo "root synced $synced, expected $EXPECTED_REVISION (did main move during the run?)" >&2
    exit 1
  fi
fi

log "check: ApplicationSets generated every expected app"
k -n argocd get applications -l platform/component=workload -o name
for env in staging prod; do
  k -n argocd get application "storefront-podinfo-$env" >/dev/null
done

log "check: HTTPS through ingress-nginx with a cert from platform-ca"
k -n storefront-dev wait --for=condition=Ready certificate/podinfo-tls --timeout=180s
issuer="$(k -n storefront-dev get secret podinfo-tls -o jsonpath='{.metadata.annotations.cert-manager\.io/issuer-name}')"
[[ "$issuer" == "platform-ca" ]] || { echo "certificate issued by '$issuer', expected platform-ca" >&2; exit 1; }
mkdir -p "$ROOT/build"
k -n cert-manager get secret platform-ca -o jsonpath='{.data.ca\.crt}' | base64 -d > "$ROOT/build/platform-ca.crt"
k -n ingress-nginx port-forward svc/ingress-nginx-controller 18443:443 >/dev/null 2>&1 &
PF_PID=$!
body=""
for _ in $(seq 1 30); do
  if body="$(curl -sS --fail --max-time 5 --cacert "$ROOT/build/platform-ca.crt" \
      --resolve podinfo.dev.localhost:18443:127.0.0.1 https://podinfo.dev.localhost:18443/)"; then
    break
  fi
  sleep 2
done
echo "$body"
grep -q '"message": "hello from dev' <<< "$body" || {
  echo "podinfo did not return the message from the ExternalSecret" >&2; exit 1; }

log "check: Kyverno admits the compliant case and rejects each broken one"
"$KUSTOMIZE" build "$ROOT/e2e/policy-cases/base" | k -n storefront-dev apply --dry-run=server -f - >/dev/null
echo "compliant deployment: admitted"
for case_dir in "$ROOT"/e2e/policy-cases/*/; do
  policy="$(basename "$case_dir")"
  [[ "$policy" == base ]] && continue
  if out="$("$KUSTOMIZE" build "$case_dir" | k -n storefront-dev apply --dry-run=server -f - 2>&1)"; then
    echo "$policy: expected a rejection, but the deployment was admitted" >&2
    exit 1
  fi
  grep -q "$policy" <<< "$out" || { echo "$policy: rejected for another reason: $out" >&2; exit 1; }
  echo "$policy: rejected"
done

log "check: a pod from team payments cannot reach storefront"
k -n payments-dev apply -f "$ROOT/e2e/probe-pod.yaml"
k -n payments-dev wait --for=condition=Ready pod/netprobe --timeout=120s
if k -n payments-dev exec netprobe -- curl -sS --max-time 5 http://podinfo.storefront-dev.svc/ >/dev/null 2>&1; then
  echo "cross-team request succeeded; default-deny is not enforced" >&2
  exit 1
fi
echo "blocked, as expected"

log "check: HPA receives metrics from metrics-server"
for _ in $(seq 1 30); do
  current="$(k -n storefront-dev get hpa podinfo -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null || true)"
  [[ -n "$current" ]] && break
  sleep 10
done
[[ -n "$current" ]] || { echo "HPA never received metrics" >&2; exit 1; }
echo "podinfo dev CPU utilization: ${current}%"

log "e2e passed"
