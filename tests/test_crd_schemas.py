from __future__ import annotations

import json
from pathlib import Path

import crd_schemas

CRD = {
    "apiVersion": "apiextensions.k8s.io/v1",
    "kind": "CustomResourceDefinition",
    "metadata": {"name": "widgets.example.test"},
    "spec": {
        "group": "example.test",
        "names": {"kind": "Widget", "plural": "widgets"},
        "scope": "Namespaced",
        "versions": [
            {
                "name": "v1",
                "served": True,
                "storage": True,
                "schema": {
                    "openAPIV3Schema": {
                        "type": "object",
                        "properties": {
                            "spec": {
                                "type": "object",
                                "properties": {
                                    "port": {"x-kubernetes-int-or-string": True},
                                    "note": {"type": "string", "nullable": True},
                                    "extra": {
                                        "type": "object",
                                        "x-kubernetes-preserve-unknown-fields": True,
                                        "properties": {"known": {"type": "string"}},
                                    },
                                    "labels": {
                                        "type": "object",
                                        "additionalProperties": {"type": "string"},
                                    },
                                },
                            }
                        },
                    }
                },
            },
            {"name": "v0", "served": False, "storage": False, "schema": {"openAPIV3Schema": {}}},
        ],
    },
}


def test_one_schema_per_served_version() -> None:
    schemas = crd_schemas.crd_to_schemas(CRD)
    assert list(schemas) == ["example.test/widget_v1.json"]


def test_strict_objects_reject_unknown_fields() -> None:
    schema = crd_schemas.crd_to_schemas(CRD)["example.test/widget_v1.json"]
    assert schema["additionalProperties"] is False
    spec = schema["properties"]["spec"]
    assert spec["additionalProperties"] is False
    # preserve-unknown-fields and explicit maps stay open
    assert "additionalProperties" not in spec["properties"]["extra"]
    assert spec["properties"]["labels"]["additionalProperties"] == {"type": "string"}


def test_root_always_allows_standard_fields() -> None:
    props = crd_schemas.crd_to_schemas(CRD)["example.test/widget_v1.json"]["properties"]
    assert {"apiVersion", "kind", "metadata"} <= set(props)


def test_int_or_string_and_nullable() -> None:
    spec = crd_schemas.crd_to_schemas(CRD)["example.test/widget_v1.json"]["properties"]["spec"]
    assert spec["properties"]["port"]["oneOf"] == [{"type": "string"}, {"type": "integer"}]
    assert spec["properties"]["note"]["type"] == ["string", "null"]


def test_input_is_not_mutated() -> None:
    before = json.dumps(CRD, sort_keys=True)
    crd_schemas.crd_to_schemas(CRD)
    assert json.dumps(CRD, sort_keys=True) == before


def test_write_schemas(tmp_path: Path) -> None:
    other = {"kind": "ConfigMap", "apiVersion": "v1"}
    count = crd_schemas.write_schemas(crd_schemas.find_crds([CRD, other]), tmp_path)
    assert count == 1
    written = json.loads((tmp_path / "example.test" / "widget_v1.json").read_text())
    assert written["$schema"].startswith("http://json-schema.org/")


def test_addon_charts_reads_pinned_versions() -> None:
    charts = {c["name"]: c for c in crd_schemas.addon_charts(crd_schemas.ROOT / "platform/argocd/addons")}
    assert set(charts) == {"cert-manager", "ingress-nginx", "metrics-server", "kyverno", "external-secrets"}
    for chart in charts.values():
        assert chart["version"][0].isdigit() or chart["version"].startswith("v"), chart
        assert chart["repo"].startswith("https://")
