"""Task 7: every parser/validator error can carry a copy-paste fix."""
import pytest

from scripts import hints
from scripts.sqlparse import parse_script


@pytest.mark.parametrize("sql, word", [
    ("CREATE TABLE a (id integer, t integer[]);", "arrays"),
    ("CREATE TABLE a (id integer, c money);", "types"),
    ("CREATE TABLE a (x integer, y integer, PRIMARY KEY (x, y));", "single-column"),
    ("CREATE TABLE a (id integer PRIMARY KEY);\nCREATE TABLE b (id integer, a_id integer REFERENCES a(id) ON UPDATE CASCADE);", "ON UPDATE"),
    ("CREATE TABLE a (id integer);\nDROP TABLE a;", "DROP"),
    ("CREATE TABLE a (id integer);\nUPDATE a SET id = 1;", "INSERT"),
])
def test_each_common_error_has_a_fix(sql, word):
    p = parse_script(sql)
    assert p.errors, sql
    fix = hints.fix_for(p.errors[-1].message)
    assert fix and word.lower() in fix.lower(), (p.errors[-1].message, fix)


def test_unknown_message_has_no_fix():
    assert hints.fix_for("something nobody has seen") is None


def test_every_hint_in_the_table_has_text():
    assert hints.TABLE and all(h["error"] and h["fix"] for h in hints.TABLE)
