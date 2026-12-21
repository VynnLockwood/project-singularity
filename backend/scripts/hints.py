"""A copy-paste fix for the errors a script check gives. `fix_for(message)` -> text or None.

TABLE is also sent to AI clients by get_script_syntax (`fix_table`), so the same advice reaches them before
they write the script and after a failed check.
"""
from __future__ import annotations

TYPES = ("text, varchar(n), integer, bigint, smallint, boolean, date, timestamp, timestamptz, uuid, jsonb, real, "
         "double precision, numeric(p,s), serial, bigserial")

# `match` is a substring of the error message; first match wins.
TABLE = [
    {"match": "arrays are not allowed", "error": "type integer[] is not supported (arrays are not allowed)",
     "fix": "Arrays are not supported. Store one row per item in a child table, or use jsonb."},
    {"match": "is not supported (allowed:", "error": "type money is not supported (allowed: ...)",
     "fix": f"Use one of these types: {TYPES}. For money use numeric(18,2)."},
    {"match": "composite primary keys", "error": "composite primary keys are not supported",
     "fix": "Use a single-column key: add an integer id column as PRIMARY KEY and a UNIQUE constraint on the pair."},
    {"match": "composite foreign keys", "error": "composite foreign keys are not supported",
     "fix": "Reference a single-column key: point the foreign key at the parent's one-column primary key."},
    {"match": "ON UPDATE actions", "error": "ON UPDATE actions are not supported",
     "fix": "Delete the ON UPDATE ... part. ON DELETE restrict, cascade, set null and no action are allowed."},
    {"match": "DEFERRABLE", "error": "DEFERRABLE constraints are not supported",
     "fix": "Remove DEFERRABLE / INITIALLY DEFERRED from the constraint."},
    {"match": "CREATE OR REPLACE VIEW", "error": "CREATE OR REPLACE VIEW is not supported",
     "fix": "Write DROP VIEW name; and then CREATE VIEW name AS SELECT ..."},
    {"match": "CREATE TABLE AS", "error": "CREATE TABLE AS / SELECT INTO is not allowed",
     "fix": "Write CREATE TABLE name (columns ...); and then load rows with INSERT ... VALUES or COPY ... FROM stdin."},
    {"match": "INSERT values must be constants", "error": "INSERT values must be constants (found now())",
     "fix": "Use plain values ('text', 12, true, NULL) in INSERT ... VALUES; leave a column out to use its DEFAULT."},
    {"match": "longer than 63 characters", "error": "identifier 'x...' is longer than 63 characters",
     "fix": "Shorten the table, column, index or constraint name to 63 characters or fewer."},
    {"match": "is not allowed in a script", "error": "UPDATE a is not allowed in a script",
     "fix": "A script only creates structure and loads rows. Replace DROP/UPDATE/DELETE/TRUNCATE with INSERT ... VALUES "
            "of the final rows, or make that change as a normal change (propose_change) after the script."},
    {"match": "CREATE TABLE IF NOT EXISTS", "error": "table 'a' is created twice",
     "fix": "Create each table once; remove the duplicate CREATE TABLE."},
    {"match": "is created twice", "error": "table 'a' is created twice",
     "fix": "Create each table once; remove the duplicate CREATE TABLE."},
    {"match": "not valid SQL", "error": "not valid SQL: syntax error at or near ...",
     "fix": "Fix the SQL syntax at that line (a missing comma, quote or semicolon is the usual cause)."},
]


def fix_for(message: str) -> str | None:
    for h in TABLE:
        if h["match"] in message:
            return h["fix"]
    return None
