#!/usr/bin/env bash
# Point every Argo CD Application, ApplicationSet and AppProject at a fork.
# Usage: scripts/set-repo-url.sh https://github.com/<you>/gitops-platform-blueprint.git
set -euo pipefail

new="${1:-}"
if [[ ! "$new" =~ ^https://[A-Za-z0-9.-]+/[A-Za-z0-9._/-]+\.git$ ]]; then
  echo "usage: $0 https://github.com/<owner>/<repo>.git" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
old="$(grep -m1 -oE 'https://[^ ]+\.git' bootstrap/root/root-app.yaml)"
if [[ "$old" == "$new" ]]; then
  echo "already pointing at $new"
  exit 0
fi

mapfile -t files < <(grep -rlF "$old" bootstrap clusters platform charts)
for f in "${files[@]}"; do
  sed -i "s#${old//./\\.}#${new}#g" "$f"
  echo "updated $f"
done
echo "repo URL: $old -> $new (${#files[@]} files). Review with: git diff"
