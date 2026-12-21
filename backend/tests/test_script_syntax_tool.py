"""Task 6: get_script_syntax tells an AI client the exact syntax, from the parser's own data."""
import pytest

from accounts.models import Role, User
from mcp_server import tools
from scripts import sqlparse, storage, validate as validate_mod

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master")]


@pytest.fixture(autouse=True)
def script_dir(settings, tmp_path):
    settings.SCRIPT_DIR = str(tmp_path / "scripts")


def editor():
    return User.objects.get_or_create(username="ed@x.io", defaults={"email": "ed@x.io", "role": Role.EDITOR})[0]


def test_types_come_from_the_parser():
    out = tools.get_script_syntax(editor())
    for t in set(sqlparse._SIMPLE_TYPES.values()):
        assert t in out["types"]
    assert "varchar(n)" in out["types"] and "numeric(p,s)" in out["types"]


def test_live_rules_are_listed_with_autofix_flag():
    out = tools.get_script_syntax(editor())
    audit = next(r for r in out["rules"] if r["name"] == "auditColumns")
    assert audit["severity"] == "block" and audit["autoFixable"] is True


def test_the_template_passes_validation_without_auto_fix(monkeypatch):
    from config.siconfig import get_config
    base = get_config()
    monkeypatch.setattr(validate_mod, "get_config", lambda: {**base, "scripts": {"autoFix": False}})
    out = tools.get_script_syntax(editor())
    s = storage.save(editor(), "t.sql", out["template"].encode())
    report = validate_mod.validate(s, None, "master")
    assert report["ok"] is True, report["summary"]


def test_statement_lists_and_fix_table_exist():
    out = tools.get_script_syntax(editor())
    assert out["statements"]["allowed"] and out["statements"]["skipped"] and out["statements"]["rejected"]
    assert out["fix_table"] and out["limits"]["maxInlineScriptBytes"] > 0


def test_it_is_an_editor_tool_and_registered():
    assert tools.TOOL_ROLES["get_script_syntax"] == "editor"
    assert "get_script_syntax" in tools.IMPL


def test_script_tools_and_server_text_point_to_the_syntax_tool():
    import asyncio

    from mcp_server import app
    registered = {t.name: t for t in asyncio.run(super(type(app.mcp), app.mcp).list_tools())}
    for name in ("submit_script", "validate_script", "get_script"):
        assert "get_script_syntax" in registered[name].description, name
    assert "get_script_syntax" in app.mcp.instructions
