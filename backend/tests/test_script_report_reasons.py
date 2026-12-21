"""Task 1: a failed script always says why (gate groups, one-line summary, trimmed for MCP)."""
import pytest

from accounts.models import Role, User
from scripts import storage, validate as validate_mod
from scripts.service import trim_report

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master")]


@pytest.fixture(autouse=True)
def script_dir(settings, tmp_path):
    settings.SCRIPT_DIR = str(tmp_path / "scripts")


def table(n: int) -> str:
    return (f"CREATE TABLE t{n} (\n  id integer NOT NULL PRIMARY KEY,\n  name text,\n"
            "  created_at timestamp with time zone DEFAULT now() NOT NULL,\n"
            "  created_by character varying(100) NOT NULL,\n"
            "  updated_at timestamp with time zone DEFAULT now() NOT NULL,\n"
            "  updated_by character varying(100) NOT NULL\n);\n")


def test_blocked_rules_have_groups_and_summary(monkeypatch):
    from config.siconfig import get_config
    base = get_config()   # auto-fix would pass this script; this test is about explaining a block
    monkeypatch.setattr(validate_mod, "get_config", lambda: {**base, "scripts": {"autoFix": False}})
    u = User.objects.create(username="ed@x.io", email="ed@x.io", role=Role.EDITOR)
    s = storage.save(u, "a.sql", "".join(table(i) for i in range(3)).encode())
    report = validate_mod.validate(s, None, "master")
    assert report["ok"] is False
    assert report["errors"] == []
    groups = {g["rule"]: g for g in report["gate"]["groups"]}
    g = groups["auditColumns"]
    assert g["severity"] == "block" and g["count"] >= 3 and g["suggestion"] == "text"
    assert "auditColumns" in report["summary"]


def test_trim_report_keeps_groups_and_summary():
    blocked = [{"rule": "r", "severity": "block", "message": f"m{i}", "op_index": i, "suggestion": None}
               for i in range(205)]
    report = {"errors": [], "gate": {"errors": [], "blocked": blocked, "warnings": blocked,
                                     "groups": [{"rule": "r", "count": 205}]}, "summary": "s"}
    out = trim_report(report)
    assert len(out["gate"]["blocked"]) == 20 and len(out["gate"]["warnings"]) == 20
    assert out["gate"]["groups"] == [{"rule": "r", "count": 205}] and out["summary"] == "s"
