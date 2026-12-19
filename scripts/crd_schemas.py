#!/usr/bin/env python3
"""Generate kubeconform JSON schemas for every CRD the platform installs.

The CRDs come from the exact chart versions pinned in platform/argocd/addons
(rendered with `helm template`) plus any extra manifest files given on the
command line (for example the rendered Argo CD install). The output layout
matches kubeconform's -schema-location template:

    <out>/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json

Schemas are made strict the same way kubeconform's openapi2jsonschema.py does
it: objects that declare properties reject unknown fields, unless the CRD
says x-kubernetes-preserve-unknown-fields.
"""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_documents(text: str) -> Iterator[dict]:
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for doc in yaml.load_all(text, Loader=loader):
        if isinstance(doc, dict):
            yield doc


def strictify(node: object) -> object:
    """Return a copy of an OpenAPI v3 schema made usable by a JSON Schema validator."""
    if isinstance(node, list):
        return [strictify(item) for item in node]
    if not isinstance(node, dict):
        return node

    out = {key: strictify(value) for key, value in node.items()}

    if out.pop("x-kubernetes-int-or-string", False) or out.get("format") == "int-or-string":
        out.pop("type", None)
        out.pop("format", None)
        out = {"oneOf": [{"type": "string"}, {"type": "integer"}], **out}

    if out.pop("nullable", False) and isinstance(out.get("type"), str):
        out["type"] = [out["type"], "null"]

    preserve = out.get("x-kubernetes-preserve-unknown-fields", False)
    if "properties" in out and "additionalProperties" not in out and not preserve:
        out["additionalProperties"] = False

    return out


def crd_to_schemas(crd: dict) -> dict[str, dict]:
    """Map relative output paths to JSON schemas, one per served CRD version."""
    spec = crd["spec"]
    group = spec["group"]
    kind = spec["names"]["kind"].lower()
    schemas: dict[str, dict] = {}
    for version in spec.get("versions", []):
        if not version.get("served", True):
            continue
        openapi = (version.get("schema") or {}).get("openAPIV3Schema")
        if openapi is None:
            continue
        schema = copy.deepcopy(openapi)
        props = schema.setdefault("properties", {})
        # Some CRDs leave these out; strict mode would then reject every object.
        props.setdefault("apiVersion", {"type": "string"})
        props.setdefault("kind", {"type": "string"})
        props.setdefault("metadata", {"type": "object"})
        strict = strictify(schema)
        strict["$schema"] = "http://json-schema.org/draft-07/schema#"
        schemas[f"{group}/{kind}_{version['name']}.json"] = strict
    return schemas


def find_crds(docs: Iterable[dict]) -> list[dict]:
    return [
        d
        for d in docs
        if d.get("kind") == "CustomResourceDefinition" and d.get("apiVersion", "").startswith("apiextensions.k8s.io/")
    ]


def addon_charts(addons_dir: Path) -> list[dict]:
    """Read chart coordinates and values from the add-on Application manifests."""
    charts = []
    for path in sorted(addons_dir.glob("*.yaml")):
        for doc in load_documents(path.read_text(encoding="utf-8")):
            if doc.get("kind") != "Application":
                continue
            source = doc["spec"].get("source") or {}
            if "chart" not in source:
                continue
            helm = source.get("helm") or {}
            charts.append(
                {
                    "name": doc["metadata"]["name"],
                    "repo": source["repoURL"],
                    "chart": source["chart"],
                    "version": str(source["targetRevision"]),
                    "release": helm.get("releaseName", doc["metadata"]["name"]),
                    "namespace": doc["spec"]["destination"]["namespace"],
                    "values": helm.get("valuesObject") or {},
                }
            )
    return charts


def render_chart(chart: dict, helm: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as fh:
        json.dump(chart["values"], fh)
        values_file = fh.name
    try:
        result = subprocess.run(
            [
                helm,
                "template",
                chart["release"],
                chart["chart"],
                "--repo",
                chart["repo"],
                "--version",
                chart["version"],
                "--namespace",
                chart["namespace"],
                "--include-crds",
                "--values",
                values_file,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    finally:
        Path(values_file).unlink(missing_ok=True)
    return result.stdout


def write_schemas(crds: Iterable[dict], out_dir: Path) -> int:
    count = 0
    for crd in crds:
        for rel, schema in crd_to_schemas(crd).items():
            target = out_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(schema, indent=1, sort_keys=True), encoding="utf-8")
            count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "schemas")
    parser.add_argument("--addons", type=Path, default=ROOT / "platform" / "argocd" / "addons")
    parser.add_argument("--helm", default="helm")
    parser.add_argument("extra", nargs="*", type=Path, help="extra manifest files that contain CRDs")
    args = parser.parse_args(argv)

    crds: list[dict] = []
    for chart in addon_charts(args.addons):
        found = find_crds(load_documents(render_chart(chart, args.helm)))
        print(f"{chart['name']}: {chart['chart']} {chart['version']} -> {len(found)} CRDs")
        crds.extend(found)
    for path in args.extra:
        found = find_crds(load_documents(path.read_text(encoding="utf-8")))
        print(f"{path}: {len(found)} CRDs")
        crds.extend(found)

    total = write_schemas(crds, args.out)
    print(f"wrote {total} schemas to {args.out}")
    return 0 if total else 1


if __name__ == "__main__":
    sys.exit(main())
