"""Script-sourced changes need a real approver.

No database: `can_decide` is pure policy over a user and a change.
"""
from types import SimpleNamespace

from approvals import service
from mcp_server.tools import TOOL_ROLES

EDITOR = SimpleNamespace(pk=1, can_edit=True, can_approve=False)
APPROVER = SimpleNamespace(pk=2, can_edit=True, can_approve=True)
_CHANGE = dict(kind="data", requester_id=1, schema="master", operations=[], original_operations=[])
PLAIN_DATA = SimpleNamespace(source="web", **_CHANGE)
SCRIPT_DATA = SimpleNamespace(source="script", **_CHANGE)


def can_decide(user, change):
    return service.can_decide(user, change, check=lambda schema, level: True)   # database access is tested elsewhere


def test_editor_cannot_decide_own_script_change():
    assert not can_decide(EDITOR, SCRIPT_DATA)


def test_approver_can_decide_a_script_change():
    assert can_decide(APPROVER, SCRIPT_DATA)


def test_editor_still_decides_own_plain_data_change():
    assert can_decide(EDITOR, PLAIN_DATA)


def test_mcp_decision_tools_start_at_editor():
    assert TOOL_ROLES["approve_change"] == "editor"
    assert TOOL_ROLES["reject_change"] == "editor"
    assert TOOL_ROLES["submit_script"] == "editor"
