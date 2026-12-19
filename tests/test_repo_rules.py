"""Repository-wide rules that a reviewer would otherwise check by hand."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RENDERED = ROOT / "build" / "rendered"
# The root Application defines which repo this is; everything else must agree
# (scripts/set-repo-url.sh rewrites them all together for a fork).
REPO_URL = yaml.safe_load((ROOT / "bootstrap/root/root-app.yaml").read_text())["spec"]["source"]["repoURL"]


def docs_in(*globs: str) -> list[tuple[Path, dict]]:
    out = []
    for pattern in globs:
        for path in sorted(ROOT.glob(pattern)):
            for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
                if isinstance(doc, dict):
                    out.append((path, doc))
    return out


ARGO_DOCS = docs_in("platform/argocd/**/*.yaml", "bootstrap/root/*.yaml")
APPLICATIONS = [(p, d) for p, d in ARGO_DOCS if d.get("kind") == "Application"]
APPSETS = [(p, d) for p, d in ARGO_DOCS if d.get("kind") == "ApplicationSet"]


def test_found_the_argo_objects() -> None:
    assert len(APPLICATIONS) >= 9
    assert len(APPSETS) == 2


@pytest.mark.parametrize(("path", "doc"), APPLICATIONS, ids=lambda v: getattr(v, "name", None) or "")
def test_git_sources_point_at_this_repo_main(path: Path, doc: dict) -> None:
    source = doc["spec"]["source"]
    if "chart" in source:
        return
    assert source["repoURL"] == REPO_URL, path
    assert source["targetRevision"] == "main", path


@pytest.mark.parametrize(("path", "doc"), APPLICATIONS, ids=lambda v: getattr(v, "name", None) or "")
def test_helm_charts_are_pinned_to_exact_versions(path: Path, doc: dict) -> None:
    source = doc["spec"]["source"]
    if "chart" not in source:
        return
    assert re.fullmatch(r"v?\d+\.\d+\.\d+", str(source["targetRevision"])), (
        f"{path}: chart version must be an exact semver, got {source['targetRevision']!r}"
    )


def test_chart_repos_are_allowed_by_the_platform_project() -> None:
    project = next(d for p, d in ARGO_DOCS if d.get("kind") == "AppProject" and d["metadata"]["name"] == "platform")
    allowed = set(project["spec"]["sourceRepos"])
    used = {d["spec"]["source"]["repoURL"] for _, d in APPLICATIONS if d["spec"]["project"] == "platform"}
    assert used <= allowed, used - allowed


def test_every_application_has_a_sync_wave() -> None:
    root_managed = [d for p, d in APPLICATIONS + APPSETS if "bootstrap" not in p.parts]
    for doc in root_managed:
        assert "argocd.argoproj.io/sync-wave" in doc["metadata"].get("annotations", {}), doc["metadata"]["name"]


def test_appsets_point_at_this_repo() -> None:
    for _, doc in APPSETS:
        for gen in doc["spec"]["generators"]:
            assert gen["git"]["repoURL"] == REPO_URL
            assert gen["git"]["revision"] == "main"
        assert doc["spec"]["template"]["spec"]["source"]["repoURL"] == REPO_URL


def test_every_policy_has_a_kyverno_test() -> None:
    kustomization = yaml.safe_load((ROOT / "platform/kyverno-policies/kustomization.yaml").read_text())
    for policy_file in kustomization["resources"]:
        name = Path(policy_file).stem
        assert (ROOT / "platform/kyverno-policies/tests" / name / "kyverno-test.yaml").is_file(), name


def test_every_team_file_has_a_name_matching_the_file() -> None:
    for path in (ROOT / "teams").glob("*.yaml"):
        assert yaml.safe_load(path.read_text())["name"] == path.stem


def test_every_app_team_has_a_team_file() -> None:
    teams = {p.stem for p in (ROOT / "teams").glob("*.yaml")}
    for overlay in (ROOT / "apps").glob("*/*/overlays/*"):
        team = overlay.relative_to(ROOT / "apps").parts[0]
        assert team in teams, f"{overlay} belongs to unknown team {team}"


@pytest.mark.skipif(not RENDERED.is_dir(), reason="run scripts/render.sh first")
def test_rendered_overlays_replaced_base_placeholders() -> None:
    for path in RENDERED.glob("app.*.yaml"):
        text = path.read_text(encoding="utf-8")
        assert "example.invalid" not in text, path
        assert "/ENV/" not in text, path


@pytest.mark.skipif(not RENDERED.is_dir(), reason="run scripts/render.sh first")
def test_rendered_overlays_differ_per_environment() -> None:
    def deployment(env: str) -> dict:
        docs = yaml.safe_load_all((RENDERED / f"app.storefront.podinfo.{env}.yaml").read_text())
        return next(d for d in docs if d["kind"] == "Deployment")

    replicas = [deployment(e)["spec"]["replicas"] for e in ("dev", "staging", "prod")]
    assert replicas == sorted(replicas) and len(set(replicas)) == 3
