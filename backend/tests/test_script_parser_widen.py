"""Task 5: valid SQL forms the parser now accepts (IF NOT EXISTS), and the ones that stay refused."""
from scripts.sqlparse import parse_script


def test_create_table_if_not_exists_is_a_plain_create():
    p = parse_script("CREATE TABLE IF NOT EXISTS a (id integer PRIMARY KEY, n text);\n")
    assert p.errors == []
    assert [o["op"] for o in p.ops] == ["create_table"] and p.ops[0]["name"] == "a"


def test_create_index_if_not_exists_is_a_plain_index():
    p = parse_script("CREATE TABLE a (id integer, n text);\nCREATE INDEX IF NOT EXISTS i1 ON a (n);\n")
    assert p.errors == []
    assert [o["op"] for o in p.ops] == ["create_table", "add_index"]


def test_table_made_twice_is_still_an_error_even_with_if_not_exists():
    p = parse_script("CREATE TABLE a (id integer);\nCREATE TABLE IF NOT EXISTS a (id integer);\n")
    assert [e.line for e in p.errors] == [2] and "created twice" in p.errors[0].message


def test_data_changing_statements_stay_errors_with_a_reason():
    for sql in ("DROP TABLE a;", "UPDATE a SET id = 1;", "DELETE FROM a;", "TRUNCATE a;"):
        p = parse_script("CREATE TABLE a (id integer);\n" + sql + "\n")
        assert len(p.errors) == 1 and p.errors[0].message, sql
