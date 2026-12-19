from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import promote

REPO = Path(__file__).resolve().parent.parent

OVERLAY = """\
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../../base
# keep this comment
images:
  - name: ghcr.io/example/app
    newTag: {tag}
replicas:
  - name: app
    count: 2
"""


def make_app(root: Path, tags: dict[str, str], app: str = "team-a/app") -> Path:
    for env, tag in tags.items():
        path = root / "apps" / app / "overlays" / env / "kustomization.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(OVERLAY.format(tag=tag), encoding="utf-8")
    return root


def read(root: Path, env: str, app: str = "team-a/app") -> str:
    return (root / "apps" / app / "overlays" / env / "kustomization.yaml").read_text(encoding="utf-8")


def test_promotes_tag_and_keeps_comments(tmp_path: Path) -> None:
    root = make_app(tmp_path, {"dev": "1.2.0", "staging": "1.1.0", "prod": "1.0.0"})

    changes = promote.promote(root, "team-a/app", "dev", "staging")

    assert changes == [promote.Change("ghcr.io/example/app", "tag 1.1.0", "tag 1.2.0")]
    staging = read(root, "staging")
    assert "newTag: 1.2.0" in staging
    assert "# keep this comment" in staging
    assert "count: 2" in staging
    assert "newTag: 1.0.0" in read(root, "prod"), "prod must not change"


def test_digest_replaces_tag(tmp_path: Path) -> None:
    root = make_app(tmp_path, {"staging": "1.1.0", "prod": "1.0.0"})
    path = root / "apps/team-a/app/overlays/staging/kustomization.yaml"
    path.write_text(path.read_text().replace("newTag: 1.1.0", "digest: sha256:" + "a" * 64), encoding="utf-8")

    promote.promote(root, "team-a/app", "staging", "prod")

    prod = read(root, "prod")
    assert "digest: sha256:" + "a" * 64 in prod
    assert "newTag" not in prod


def test_nothing_to_do_returns_no_changes(tmp_path: Path) -> None:
    root = make_app(tmp_path, {"dev": "1.0.0", "staging": "1.0.0"})
    assert promote.promote(root, "team-a/app", "dev", "staging") == []


@pytest.mark.parametrize(
    ("source", "target"),
    [("dev", "prod"), ("prod", "staging"), ("staging", "dev"), ("dev", "dev")],
)
def test_rejects_skipping_or_reversing_environments(tmp_path: Path, source: str, target: str) -> None:
    root = make_app(tmp_path, {"dev": "1.2.0", "staging": "1.1.0", "prod": "1.0.0"})
    with pytest.raises(promote.PromotionError, match="not an allowed promotion"):
        promote.promote(root, "team-a/app", source, target)


@pytest.mark.parametrize("app", ["../etc", "team-a/app/../../x", "Team/App", "team-a", "a/b; rm -rf /"])
def test_rejects_bad_app_names(tmp_path: Path, app: str) -> None:
    with pytest.raises(promote.PromotionError, match="team>/<app"):
        promote.promote(tmp_path, app, "dev", "staging")


def test_missing_image_in_target(tmp_path: Path) -> None:
    root = make_app(tmp_path, {"dev": "1.2.0", "staging": "1.1.0"})
    path = root / "apps/team-a/app/overlays/staging/kustomization.yaml"
    path.write_text(path.read_text().replace("ghcr.io/example/app", "ghcr.io/example/other"), encoding="utf-8")
    with pytest.raises(promote.PromotionError, match="not in staging"):
        promote.promote(root, "team-a/app", "dev", "staging")


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_app(tmp_path, {"dev": "1.2.0", "staging": "1.1.0"})
    args = ["--app", "team-a/app", "--from", "dev", "--to", "staging", "--root", str(root)]
    assert promote.main(args) == 0
    assert "tag 1.1.0 -> tag 1.2.0" in capsys.readouterr().out
    assert promote.main(args) == 3
    assert promote.main(["--app", "nope", "--from", "dev", "--to", "staging", "--root", str(root)]) == 2


def test_real_repo_overlays_are_promotable(tmp_path: Path) -> None:
    """The shipped podinfo overlays work with the script (on a copy)."""
    shutil.copytree(REPO / "apps", tmp_path / "apps")
    changes = promote.promote(tmp_path, "storefront/podinfo", "dev", "staging")
    dev_tag = next(line for line in read(tmp_path, "dev", "storefront/podinfo").splitlines() if "newTag" in line)
    assert dev_tag.strip() in read(tmp_path, "staging", "storefront/podinfo")
    assert len(changes) <= 1
