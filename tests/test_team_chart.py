"""Render charts/team-namespaces with helm and check what a team gets."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "charts" / "team-namespaces"
HELM = os.environ.get("HELM") or shutil.which("helm")

pytestmark = pytest.mark.skipif(HELM is None, reason="helm not installed")


def render(values: dict | Path, tmp_path: Path) -> list[dict]:
    if isinstance(values, dict):
        path = tmp_path / "values.yaml"
        path.write_text(yaml.safe_dump(values), encoding="utf-8")
    else:
        path = values
    out = subprocess.run(
        [HELM, "template", "t", str(CHART), "--namespace", "argocd", "-f", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def render_error(values: dict, tmp_path: Path) -> str:
    path = tmp_path / "values.yaml"
    path.write_text(yaml.safe_dump(values), encoding="utf-8")
    proc = subprocess.run([HELM, "template", "t", str(CHART), "-f", str(path)], capture_output=True, text=True)
    assert proc.returncode != 0
    return proc.stderr


def by_kind(docs: list[dict], kind: str) -> list[dict]:
    return [d for d in docs if d["kind"] == kind]


@pytest.fixture
def storefront(tmp_path: Path) -> list[dict]:
    return render(ROOT / "teams" / "storefront.yaml", tmp_path)


def test_one_namespace_per_environment_with_pod_security(storefront: list[dict]) -> None:
    namespaces = {n["metadata"]["name"]: n for n in by_kind(storefront, "Namespace")}
    assert set(namespaces) == {"storefront-dev", "storefront-staging", "storefront-prod"}
    for ns in namespaces.values():
        labels = ns["metadata"]["labels"]
        assert labels["team"] == "storefront"
        assert labels["pod-security.kubernetes.io/enforce"] == "restricted"
        assert "Prune=false" in ns["metadata"]["annotations"]["argocd.argoproj.io/sync-options"]


def test_quota_overrides_merge_with_defaults(storefront: list[dict]) -> None:
    quotas = {q["metadata"]["namespace"]: q["spec"]["hard"] for q in by_kind(storefront, "ResourceQuota")}
    assert quotas["storefront-prod"]["requests.cpu"] == "4"
    assert quotas["storefront-prod"]["services.loadbalancers"] == "0"  # default kept
    assert quotas["storefront-staging"]["requests.cpu"] == "2"  # pure default


def test_every_namespace_denies_by_default(storefront: list[dict]) -> None:
    policies = by_kind(storefront, "NetworkPolicy")
    deny = [p for p in policies if p["metadata"]["name"] == "default-deny-all"]
    assert len(deny) == 3
    for p in deny:
        assert p["spec"]["podSelector"] == {}
        assert set(p["spec"]["policyTypes"]) == {"Ingress", "Egress"}
        assert "ingress" not in p["spec"] and "egress" not in p["spec"]


def test_developers_edit_only_where_configured(storefront: list[dict]) -> None:
    bindings = {
        b["metadata"]["namespace"]: b["roleRef"]["name"]
        for b in by_kind(storefront, "RoleBinding")
        if b["metadata"]["name"] == "team-developers"
    }
    assert bindings == {"storefront-dev": "edit", "storefront-staging": "view", "storefront-prod": "view"}


def test_appproject_is_scoped_to_team_namespaces(storefront: list[dict]) -> None:
    (project,) = by_kind(storefront, "AppProject")
    spec = project["spec"]
    assert project["metadata"]["name"] == "team-storefront"
    assert {d["namespace"] for d in spec["destinations"]} == {
        "storefront-dev",
        "storefront-staging",
        "storefront-prod",
    }
    assert spec["clusterResourceWhitelist"] == []
    kinds = {k["kind"] for k in spec["namespaceResourceWhitelist"]}
    assert "Secret" not in kinds, "plain Secrets must come from ExternalSecrets"
    assert "ResourceQuota" not in kinds and "LimitRange" not in kinds and "RoleBinding" not in kinds
    assert spec["syncWindows"][0]["kind"] == "deny"


def test_team_without_staging(tmp_path: Path) -> None:
    docs = render(ROOT / "teams" / "payments.yaml", tmp_path)
    assert {n["metadata"]["name"] for n in by_kind(docs, "Namespace")} == {"payments-dev", "payments-prod"}
    assert not [b for b in by_kind(docs, "RoleBinding") if b["metadata"]["name"] == "team-viewers"]


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({"name": "Bad_Name", "environments": {"dev": {}}}, "name"),
        ({"name": "ok", "environments": {"qa": {}}}, "'qa'"),
        ({"name": "ok", "environments": {"dev": {"access": "admin"}}}, "access"),
        ({"name": "ok", "environments": {}}, "environments"),
    ],
)
def test_bad_team_files_are_rejected(tmp_path: Path, values: dict, error: str) -> None:
    assert error in render_error(values, tmp_path)
