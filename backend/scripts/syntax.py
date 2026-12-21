"""What an AI client must know to write a script that passes the first time (the MCP tool get_script_syntax).

Everything that can drift is read from the code that enforces it: the type list from the parser, the rules from
the live rule set, the fix table from `hints`. The template is a script the tests validate.
"""
from __future__ import annotations

from config.siconfig import get_config
from settings_app import services as rule_service

from . import autofix, hints, sqlparse

ALLOWED = [
    "CREATE TABLE (columns, NOT NULL, DEFAULT, PRIMARY KEY, UNIQUE, REFERENCES parent(col) ON DELETE ..., CHECK)",
    "ALTER TABLE ... ADD CONSTRAINT (PRIMARY KEY, UNIQUE, FOREIGN KEY, CHECK), ADD GENERATED AS IDENTITY, "
    "ALTER COLUMN SET/DROP DEFAULT or NOT NULL",
    "CREATE [UNIQUE] INDEX name ON table (plain columns) - btree only",
    "COMMENT ON TABLE / COLUMN",
    "CREATE VIEW / DROP VIEW (SELECT only)",
    "CREATE TYPE name AS ENUM (...), ALTER TYPE name ADD VALUE 'x'",
    "INSERT INTO t (cols) VALUES (...), (...) with constants only",
    "COPY t (cols) FROM stdin; (text format, then the rows, then \\.)",
    "CREATE TABLE / INDEX IF NOT EXISTS (treated as a plain create)",
    "BEGIN, COMMIT, SET, set_config('search_path', ...), OWNER TO, psql meta lines (read and ignored)",
]
SKIPPED = [
    "CREATE EXTENSION, CREATE SEQUENCE and nextval defaults: left out, listed in report.skipped",
    "GRANT / REVOKE: permissions are managed in the app",
    "CREATE FUNCTION / TRIGGER / RULE / POLICY: NOT imported, so that logic will be missing (tell the user)",
]
REJECTED = [
    {"what": "DROP, UPDATE, DELETE, TRUNCATE", "why": "a script only creates structure and loads rows",
     "instead": "INSERT the final rows; use propose_change for later edits"},
    {"what": "arrays, composite primary/foreign keys, ON UPDATE actions, DEFERRABLE",
     "why": "the gate cannot hold them", "instead": "single-column keys; jsonb or a child table for arrays"},
    {"what": "CREATE TABLE AS / SELECT INTO / CREATE OR REPLACE VIEW", "why": "unchecked data or structure",
     "instead": "CREATE TABLE then INSERT; DROP VIEW then CREATE VIEW"},
    {"what": "INSERT with functions, subqueries, ON CONFLICT, RETURNING", "why": "values must be constants",
     "instead": "plain values; leave a column out to use its DEFAULT"},
]

TEMPLATE = """\
-- One database per file. Tables first, then rows. Every table has the audit columns the rules ask for.
CREATE TABLE district (
    district_id integer NOT NULL PRIMARY KEY,
    name text NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    created_by text NOT NULL,
    is_active boolean DEFAULT true NOT NULL
);

CREATE TABLE subdistrict (
    subdistrict_id integer NOT NULL PRIMARY KEY,
    district_id integer NOT NULL REFERENCES district (district_id) ON DELETE restrict,
    name text NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    created_by text NOT NULL,
    is_active boolean DEFAULT true NOT NULL
);

COMMENT ON TABLE district IS 'Districts';

INSERT INTO district (district_id, name, created_by) VALUES (1, 'North', 'import'), (2, 'South', 'import');
INSERT INTO subdistrict (subdistrict_id, district_id, name, created_by) VALUES (1, 1, 'North A', 'import');
"""


def _types() -> list[str]:
    plain = sorted(set(sqlparse._SIMPLE_TYPES.values()) | set(sqlparse._SERIAL_TYPES.values()))
    return plain + ["varchar(n)", "numeric", "numeric(p,s)", "serial", "bigserial", "smallserial"]


def get_script_syntax() -> dict:
    limits = get_config()["limits"]
    return {
        "read_this_first": (
            "A script is parsed, never run. Use only the statements in `allowed`. Write the file like the "
            "`template`, check `rules` before choosing column names and types, and call submit_script. If a "
            "check fails, report.summary says why, report.errors[].fix and report.gate.groups[].suggestion say "
            "how to fix it, and report.adjusted lists what the system already changed for you."),
        "statements": {"allowed": ALLOWED, "skipped": SKIPPED, "rejected": REJECTED},
        "types": _types(),
        "defaults": ["constants", "now()", "CURRENT_TIMESTAMP", "current_date", "gen_random_uuid()"],
        "rules": [
            {"name": r["name"], "severity": r["severity"], "description": r["description"],
             "autoFixable": r["name"] in autofix.FIXERS}
            for r in rule_service.active_rules() if r.get("enabled", True)],
        "auto_fix": bool(get_config().get("scripts", {}).get("autoFix", True)),
        "limits": {k: limits[k] for k in ("maxInlineScriptBytes", "maxScriptBytes", "maxScriptRows", "maxOpsPerScript")},
        "template": TEMPLATE,
        "fix_table": [{"error": h["error"], "fix": h["fix"]} for h in hints.TABLE],
    }
