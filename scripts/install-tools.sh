#!/usr/bin/env bash
# Installs the CLI tools this repo needs into .tools/bin (linux/amd64 only).
# Every download is pinned to a version and checked against a SHA-256 that I
# copied from the upstream release (or computed from it and cross-checked
# with the upstream checksum file). Dependabot does not see these, so bump
# them by hand: change the version, then the hash.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="${TOOLS_BIN:-$ROOT/.tools/bin}"
mkdir -p "$BIN"

if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
  echo "install-tools.sh only supports linux/amd64 (CI and the docker-based 'make docker-ci')." >&2
  exit 1
fi

KUSTOMIZE_VERSION="5.8.3"
KUSTOMIZE_SHA256="cb9e31198d3f63b44848bd0afc4c8efc56e6cfef9c93a4a39a211940e6decd61"
KUBECONFORM_VERSION="0.8.0"
KUBECONFORM_SHA256="9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883"
KYVERNO_VERSION="1.20.0"
KYVERNO_SHA256="06b8f3ca7b5626473be8fb4d343ad54ab84e317142766f72420e7d44b80942e2"
HELM_VERSION="4.3.3"
HELM_SHA256="6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656"
KIND_VERSION="0.33.0"
KIND_SHA256="aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d"
KUBECTL_VERSION="1.37.4"
KUBECTL_SHA256="dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8"
SHELLCHECK_VERSION="0.12.0"
SHELLCHECK_SHA256="28827970d4166f58329182a0593f506ea54b40e34f18414ff43392baff9dc754"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# fetch URL SHA256 OUTFILE
fetch() {
  local url="$1" sum="$2" out="$3"
  curl -fsSL --retry 3 --retry-delay 2 -o "$out" "$url"
  echo "$sum  $out" | sha256sum --check --quiet -
}

# have NAME VERSION_STRING ARGS...: true if $BIN/NAME exists and prints the pinned version
have() {
  [[ -x "$BIN/$1" ]] && grep -qF -- "$2" <<< "$("$BIN/$1" "${@:3}" 2>/dev/null)"
}

if ! have kustomize "v$KUSTOMIZE_VERSION" version; then
  fetch "https://github.com/kubernetes-sigs/kustomize/releases/download/kustomize%2Fv${KUSTOMIZE_VERSION}/kustomize_v${KUSTOMIZE_VERSION}_linux_amd64.tar.gz" \
    "$KUSTOMIZE_SHA256" "$TMP/kustomize.tgz"
  tar -xzf "$TMP/kustomize.tgz" -C "$BIN" kustomize
fi

if ! have kubeconform "v$KUBECONFORM_VERSION" -v; then
  fetch "https://github.com/yannh/kubeconform/releases/download/v${KUBECONFORM_VERSION}/kubeconform-linux-amd64.tar.gz" \
    "$KUBECONFORM_SHA256" "$TMP/kubeconform.tgz"
  tar -xzf "$TMP/kubeconform.tgz" -C "$BIN" kubeconform
fi

if ! have kyverno "$KYVERNO_VERSION" version; then
  fetch "https://github.com/kyverno/kyverno/releases/download/v${KYVERNO_VERSION}/kyverno-cli_v${KYVERNO_VERSION}_linux_x86_64.tar.gz" \
    "$KYVERNO_SHA256" "$TMP/kyverno.tgz"
  tar -xzf "$TMP/kyverno.tgz" -C "$BIN" kyverno
fi

if ! have helm "v$HELM_VERSION" version --short; then
  fetch "https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz" "$HELM_SHA256" "$TMP/helm.tgz"
  tar -xzf "$TMP/helm.tgz" -C "$TMP"
  install -m 0755 "$TMP/linux-amd64/helm" "$BIN/helm"
fi

if ! have kind "v$KIND_VERSION" version; then
  fetch "https://github.com/kubernetes-sigs/kind/releases/download/v${KIND_VERSION}/kind-linux-amd64" "$KIND_SHA256" "$TMP/kind"
  install -m 0755 "$TMP/kind" "$BIN/kind"
fi

if ! have kubectl "v$KUBECTL_VERSION" version --client; then
  fetch "https://dl.k8s.io/release/v${KUBECTL_VERSION}/bin/linux/amd64/kubectl" "$KUBECTL_SHA256" "$TMP/kubectl"
  install -m 0755 "$TMP/kubectl" "$BIN/kubectl"
fi

if ! have shellcheck "$SHELLCHECK_VERSION" --version; then
  fetch "https://github.com/koalaman/shellcheck/releases/download/v${SHELLCHECK_VERSION}/shellcheck-v${SHELLCHECK_VERSION}.linux.x86_64.tar.xz" \
    "$SHELLCHECK_SHA256" "$TMP/shellcheck.txz"
  tar -xJf "$TMP/shellcheck.txz" -C "$TMP"
  install -m 0755 "$TMP/shellcheck-v${SHELLCHECK_VERSION}/shellcheck" "$BIN/shellcheck"
fi

echo "tools installed in $BIN"
