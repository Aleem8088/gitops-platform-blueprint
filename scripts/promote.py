#!/usr/bin/env python3
"""Promote an app's image from one environment overlay to the next.

Copies the `images:` entries (newTag / digest) from
apps/<team>/<app>/overlays/<from>/kustomization.yaml into the <to> overlay.
Only dev -> staging and staging -> prod are allowed, so nothing reaches prod
without having run in staging first. Comments and formatting in the target
file are preserved.

Exit codes: 0 promoted, 3 nothing to do (already identical), 2 bad input.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
PROMOTION_PATH = {("dev", "staging"), ("staging", "prod")}
APP_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?/[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
IMAGE_FIELDS = ("newName", "newTag", "digest")


class PromotionError(Exception):
    """Input that must not be promoted."""


@dataclass(frozen=True)
class Change:
    image: str
    before: str
    after: str


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096
    return y


def overlay_file(root: Path, app: str, env: str) -> Path:
    return root / "apps" / app / "overlays" / env / "kustomization.yaml"


def describe(entry: dict) -> str:
    parts = []
    if entry.get("newName"):
        parts.append(str(entry["newName"]))
    if entry.get("newTag"):
        parts.append(f"tag {entry['newTag']}")
    if entry.get("digest"):
        parts.append(f"digest {entry['digest']}")
    return ", ".join(parts) or "(unset)"


def promote(root: Path, app: str, source: str, target: str) -> list[Change]:
    if not APP_RE.match(app):
        raise PromotionError(f"app must look like <team>/<app>, got {app!r}")
    if (source, target) not in PROMOTION_PATH:
        allowed = ", ".join(f"{a}->{b}" for a, b in sorted(PROMOTION_PATH))
        raise PromotionError(f"{source}->{target} is not an allowed promotion ({allowed})")

    src_path = overlay_file(root, app, source)
    dst_path = overlay_file(root, app, target)
    for path in (src_path, dst_path):
        if not path.is_file():
            raise PromotionError(f"missing overlay: {path.relative_to(root)}")

    y = _yaml()
    src = y.load(src_path.read_text(encoding="utf-8"))
    dst = y.load(dst_path.read_text(encoding="utf-8"))

    src_images = {e["name"]: e for e in (src.get("images") or [])}
    if not src_images:
        raise PromotionError(f"{src_path.relative_to(root)} pins no images")
    dst_images = dst.get("images")
    if dst_images is None:
        raise PromotionError(f"{dst_path.relative_to(root)} has no images: block to update")

    changes: list[Change] = []
    for name, src_entry in src_images.items():
        if not any(src_entry.get(f) for f in ("newTag", "digest")):
            raise PromotionError(f"{name} in {source} has neither newTag nor digest")
        dst_entry = next((e for e in dst_images if e["name"] == name), None)
        if dst_entry is None:
            raise PromotionError(f"{name} is pinned in {source} but not in {target}")
        before = describe(dst_entry)
        for field in IMAGE_FIELDS:
            if field in src_entry:
                dst_entry[field] = src_entry[field]
            elif field in dst_entry:
                del dst_entry[field]
        after = describe(dst_entry)
        if before != after:
            changes.append(Change(name, before, after))

    if changes:
        with dst_path.open("w", encoding="utf-8", newline="\n") as fh:
            y.dump(dst, fh)
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app", required=True, help="<team>/<app>, e.g. storefront/podinfo")
    parser.add_argument("--from", dest="source", required=True, choices=["dev", "staging"])
    parser.add_argument("--to", dest="target", required=True, choices=["staging", "prod"])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    try:
        changes = promote(args.root, args.app, args.source, args.target)
    except PromotionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not changes:
        print(f"{args.app}: {args.target} already matches {args.source}; nothing to promote")
        return 3
    for change in changes:
        print(f"{args.app} {args.source}->{args.target}: {change.image}: {change.before} -> {change.after}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
