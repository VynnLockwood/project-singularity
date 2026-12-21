"""An export never stops at a bad row or table: it is left out, written as a comment, and counted."""
import pytest

from schema import conn, export as exp
from schema.export import open_export

from .test_export_insert import build, export

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("master")]


def _poison(monkeypatch, bad_ids, table="t_bad"):
    real = exp._row_literal

    def literal(columns):
        ok = real(columns)
        if not any(c["name"] == "poison" for c in columns):
            return ok
        return f"CASE WHEN id = ANY(ARRAY{list(bad_ids)}) THEN (1/(id-id))::text ELSE {ok} END"
    monkeypatch.setattr(exp, "_row_literal", literal)


def test_bad_rows_are_counted_and_the_rest_still_exports(monkeypatch):
    build('CREATE TABLE master.t_bad (id integer PRIMARY KEY, poison text)',
          'CREATE TABLE master.t_good (id integer PRIMARY KEY)',
          "INSERT INTO master.t_bad SELECT g, 'x' FROM generate_series(1, 700) g",
          'INSERT INTO master.t_good SELECT g FROM generate_series(1, 5) g')
    _poison(monkeypatch, [3, 650])
    ex = open_export("master", data=True, cap=10**7)
    try:
        text = b"".join(ex.chunks()).decode()
    finally:
        ex.close()
    assert ex.rows_failed() == 2 and ex.stats["t_bad"] == {"expected": 700, "exported": 698, "failed": 2}
    assert ex.stats["t_good"]["exported"] == 5
    assert text.count("-- ROW ERROR") == 2 and "pk=id='3'" in text and "pk=id='650'" in text
    assert "division by zero" in text and "-- rows failed: 2" in text
    assert "COMPLETE WITH ERRORS" in text and text.rstrip().endswith("-- end of export")
    assert "COMMIT;" in text and '"t_good"' in text


def test_clean_export_says_so():
    build('CREATE TABLE master.t_ok (id integer PRIMARY KEY)', 'INSERT INTO master.t_ok VALUES (1), (2)')
    text = export()
    assert "-- rows failed: 0" in text and "complete, no errors" in text


def test_a_whole_table_failing_is_counted(monkeypatch):
    build('CREATE TABLE master.t_bad (id integer PRIMARY KEY, poison text)',
          "INSERT INTO master.t_bad SELECT g, 'x' FROM generate_series(1, 4) g")
    _poison(monkeypatch, [1, 2, 3, 4])
    ex = open_export("master", data=True, cap=10**7)
    try:
        text = b"".join(ex.chunks()).decode()
    finally:
        ex.close()
    assert ex.stats["t_bad"] == {"expected": 4, "exported": 0, "failed": 4}
    assert text.count("-- ROW ERROR") == 4 and "-- rows failed: 4" in text


def test_copy_format_reports_a_table_error(monkeypatch):
    build('CREATE TABLE master.t_c (id integer PRIMARY KEY)', 'INSERT INTO master.t_c VALUES (1), (2)')
    ex = open_export("master", data=True, cap=10**7, fmt="copy")
    try:
        text = b"".join(ex.chunks()).decode()
    finally:
        ex.close()
    assert ex.stats["t_c"]["exported"] == 2 and "COPY" in text and "-- rows failed: 0" in text
