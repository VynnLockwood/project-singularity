"""Tasks 3-4: scripts.autoFix switch and the auto-fix pass (valid SQL that only breaks a fixable rule passes)."""
import pytest

from accounts.models import Role, User
from config.siconfig import get_config
from scripts import autofix, service, storage, validate as validate_mod
from scripts.models import Script

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master")]


@pytest.fixture(autouse=True)
def script_dir(settings, tmp_path):
    settings.SCRIPT_DIR = str(tmp_path / "scripts")


def table(n: int) -> str:
    return (f"CREATE TABLE t{n} (\n  t{n}_id integer NOT NULL PRIMARY KEY,\n  name text,\n"
            "  created_at timestamp with time zone DEFAULT now() NOT NULL,\n"
            "  created_by character varying(100) NOT NULL,\n"
            "  updated_at timestamp with time zone DEFAULT now() NOT NULL,\n"
            "  is_active boolean DEFAULT true NOT NULL\n);\n")


def make(n=3) -> Script:
    u = User.objects.get_or_create(username="ed@x.io", defaults={"email": "ed@x.io", "role": Role.EDITOR})[0]
    return storage.save(u, "a.sql", "".join(table(i) for i in range(n)).encode())


def test_default_is_on():
    assert get_config()["scripts"]["autoFix"] is True


def test_audit_columns_fixed_and_listed():
    report = validate_mod.validate(make(), None, "master")
    assert report["ok"] is True, report["summary"]
    assert report["adjusted"] == [{"rule": "auditColumns", "count": 3, "change": "created_by: varchar(100) -> text"}]


def test_autofix_off_keeps_block(monkeypatch):
    base = get_config()
    monkeypatch.setattr(validate_mod, "get_config", lambda: {**base, "scripts": {"autoFix": False}})
    report = validate_mod.validate(make(), None, "master")
    assert report["ok"] is False and report["adjusted"] == []
    assert report["gate"]["groups"][0]["rule"] == "auditColumns"


def test_unfixable_hit_stays_blocked():
    ops = [{"op": "create_table", "name": "t", "columns": []}]
    viol = [{"rule": "noSuchFixer", "severity": "block", "message": "x", "op_index": 0, "suggestion": "text"}]
    out, adjusted = autofix.apply_fixes(ops, viol)
    assert out == ops and adjusted == []


def test_submit_applies_the_same_fix():
    s = make()
    assert validate_mod.validate(s, None, "master")["ok"]
    s.refresh_from_db()
    ops = service._bound_ops(s, service.as_progress(None))
    cols = {c["name"]: c["type"] for o in ops if o.get("op") == "create_table" for c in o["columns"]}
    assert cols["created_by"] == "text"


def test_fixed_script_submits_a_change():
    s = make()
    assert validate_mod.validate(s, None, "master")["ok"]
    change = service.submit(s.owner, s.pk)
    assert change.pk and Script.objects.get(pk=s.pk).status == Script.Status.SUBMITTED
