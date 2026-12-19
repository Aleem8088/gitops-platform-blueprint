#!/usr/bin/env bash
# Render every manifest Argo CD would apply into build/rendered/, one file per
# Argo CD source: kustomize directories, every app overlay, and the team chart
# once per team file. Fails on the first directory that does not build.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/build/rendered"
KUSTOMIZE="${KUSTOMIZE:-kustomize}"
HELM="${HELM:-helm}"

rm -rf "$OUT" "$ROOT/build/wrappers"
mkdir -p "$OUT"
cd "$ROOT"

build() {
  local dir="$1" name="$2"
  echo "kustomize build $dir"
  "$KUSTOMIZE" build "$dir" > "$OUT/$name.yaml"
}

build bootstrap/argocd bootstrap-argocd
build bootstrap/root bootstrap-root
build clusters/kind cluster-kind
build platform/cert-manager cert-manager-issuers
build platform/external-secrets secret-stores
build platform/kyverno-policies kyverno-policies

# App overlays carry no namespace; Argo CD puts them in <team>-<env>. A small
# wrapper kustomization does the same here, so the policy check in
# validate.sh sees the objects exactly where the cluster would.
found=0
for overlay in apps/*/*/overlays/*/; do
  overlay="${overlay%/}"
  IFS=/ read -r _ team app _ env <<< "$overlay"
  wrapper="$ROOT/build/wrappers/$team.$app.$env"
  mkdir -p "$wrapper"
  cat > "$wrapper/kustomization.yaml" <<EOF
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: $team-$env
resources:
  - ../../../$overlay
EOF
  echo "kustomize build $overlay (namespace $team-$env)"
  "$KUSTOMIZE" build "$wrapper" > "$OUT/app.$team.$app.$env.yaml"
  found=$((found + 1))
done
if [[ $found -eq 0 ]]; then
  echo "no app overlays found under apps/" >&2
  exit 1
fi

for team_file in teams/*.yaml; do
  team="$(basename "$team_file" .yaml)"
  echo "helm template team-$team charts/team-namespaces -f $team_file"
  "$HELM" template "team-$team" charts/team-namespaces --namespace argocd \
    -f "$team_file" > "$OUT/team-$team.yaml"
done

echo "rendered $(find "$OUT" -name '*.yaml' | wc -l) files into build/rendered"
