"""Run the custom Argo CD health checks (Lua) against sample objects.

Argo CD runs these scripts with gopher-lua (Lua 5.1 semantics); lupa embeds
Lua 5.4. The scripts only use features common to both.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from lupa import LuaRuntime

HEALTH_DIR = Path(__file__).resolve().parent.parent / "bootstrap" / "argocd" / "health"


def run(script: str, obj: dict) -> dict:
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.globals().obj = lua.table_from(obj, recursive=True)
    source = (HEALTH_DIR / script).read_text(encoding="utf-8")
    result = lua.execute(source)
    return {"status": result["status"], "message": result["message"]}


@pytest.mark.parametrize(
    ("obj", "status"),
    [
        ({}, "Progressing"),
        ({"status": {}}, "Progressing"),
        ({"status": {"health": {"status": "Healthy"}}}, "Healthy"),
        ({"status": {"health": {"status": "Degraded", "message": "pod crashloop"}}}, "Degraded"),
        ({"status": {"health": {"status": "Missing"}}}, "Missing"),
    ],
)
def test_application_health_mirrors_child(obj: dict, status: str) -> None:
    assert run("application.lua", obj)["status"] == status


def test_application_health_keeps_child_message() -> None:
    result = run("application.lua", {"status": {"health": {"status": "Degraded", "message": "pod crashloop"}}})
    assert result["message"] == "pod crashloop"


def test_kyverno_policy_ready() -> None:
    obj = {"status": {"conditionStatus": {"ready": True, "conditions": []}}}
    assert run("kyverno-policy.lua", obj)["status"] == "Healthy"


def test_kyverno_policy_without_status_is_progressing() -> None:
    assert run("kyverno-policy.lua", {"metadata": {"name": "x"}})["status"] == "Progressing"


def test_kyverno_policy_failed_condition_is_degraded() -> None:
    obj = {
        "status": {
            "conditionStatus": {
                "ready": False,
                "conditions": [
                    {"type": "WebhookConfigured", "status": "True", "message": "ok"},
                    {"type": "RBACPermissionsGranted", "status": "False", "message": "missing list on pods"},
                ],
            }
        }
    }
    result = run("kyverno-policy.lua", obj)
    assert result["status"] == "Degraded"
    assert result["message"] == "RBACPermissionsGranted: missing list on pods"


def test_kyverno_policy_not_ready_without_failure_waits() -> None:
    obj = {"status": {"conditionStatus": {"ready": False, "message": "compiling"}}}
    result = run("kyverno-policy.lua", obj)
    assert result == {"status": "Progressing", "message": "compiling"}
