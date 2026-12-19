#!/usr/bin/env bash
# Validate the rendered manifests:
#   1. kubeconform (strict) against Kubernetes schemas plus schemas generated
#      from the CRDs of the pinned add-on charts and Argo CD;
#   2. every app overlay against the Kyverno policies, with the namespace
#      labels the team chart would give it, so an overlay that the cluster
#      would reject fails here first.
# Run scripts/render.sh first.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RENDERED="$ROOT/build/rendered"
SCHEMAS="$ROOT/build/schemas"
KUBECONFORM="${KUBECONFORM:-kubeconform}"
KYVERNO="${KYVERNO:-kyverno}"
PYTHON="${PYTHON:-python3}"
K8S_VERSION="${K8S_VERSION:-1.37.0}"

cd "$ROOT"

if [[ ! -d "$RENDERED" ]]; then
  echo "build/rendered is missing; run scripts/render.sh first" >&2
  exit 1
fi

if [[ ! -d "$SCHEMAS" || -n "${REFRESH_SCHEMAS:-}" ]]; then
  rm -rf "$SCHEMAS"
  "$PYTHON" scripts/crd_schemas.py --out "$SCHEMAS" "$RENDERED/bootstrap-argocd.yaml"
fi

echo "== kubeconform (Kubernetes $K8S_VERSION, strict)"
# CustomResourceDefinitions are skipped: the only ones rendered are Argo CD's
# own, copied verbatim from the pinned upstream release, and the published
# Kubernetes schemas do not include the CRD kind itself.
"$KUBECONFORM" -strict -summary -output text \
  -kubernetes-version "$K8S_VERSION" \
  -skip CustomResourceDefinition \
  -schema-location default \
  -schema-location "$SCHEMAS/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
  "$RENDERED"

echo "== kyverno apply: app overlays against platform policies"
status=0
for file in "$RENDERED"/app.*.yaml; do
  name="$(basename "$file" .yaml)"           # app.<team>.<app>.<env>
  IFS=. read -r _ team _ env <<< "$name"
  ns="$team-$env"
  values="$(mktemp)"
  cat > "$values" <<EOF
apiVersion: cli.kyverno.io/v1alpha1
kind: Value
metadata:
  name: values
namespaceSelector:
  - name: $ns
    labels:
      team: $team
      env: $env
EOF
  echo "-- $name (namespace $ns)"
  if ! "$KYVERNO" apply "$RENDERED/kyverno-policies.yaml" --resource "$file" \
      --values-file "$values" --remove-color --table; then
    status=1
  fi
  rm -f "$values"
done
exit $status
