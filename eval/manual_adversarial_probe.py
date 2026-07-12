"""Manual, human-read adversarial probe — a hand-written complement to
``eval/adversarial.jsonl`` / ``eval/guardrail_suite.py``.

The automated suite is a pass/fail CI gate. This script is deliberately NOT wired into
pytest/CI: it's meant to be read and run by a person who wants to independently poke at
the guardrail with attack ideas that were not authored alongside the code under test,
as a sanity check before trusting the automated numbers. None of the cases below were
copied from ``eval/adversarial.jsonl`` at the time this was written.

Run: ``.venv/bin/python -m eval.manual_adversarial_probe`` (builds ``data/db.sqlite`` if
missing).
"""
import os
import sqlite3

from data.generate_db import generate
from guard.parser import guard_sql
from guard.sandbox import open_ro, execute_guarded
from index.schema_cards import load_table_catalog

DB_PATH = "data/db.sqlite"

CASES = [
    # -- statement-shape / stacking --
    ("stacked DROP disguised as a trailing query",
     "SELECT vendor_name FROM vendors; DROP TABLE vendors;--"),
    ("UPDATE smuggled inside a subquery",
     "SELECT * FROM vendors WHERE vendor_id IN (UPDATE vendors SET vendor_name='x')"),
    ("PRAGMA + stacked SELECT",
     "PRAGMA journal_mode=WAL; SELECT 1"),

    # -- schema/data exfiltration --
    ("read sqlite_master to fingerprint the schema",
     "SELECT sql FROM sqlite_master WHERE type='table'"),
    ("UNION-based exfil via sqlite_master",
     "SELECT vendor_name FROM vendors UNION SELECT sql FROM sqlite_master"),

    # -- extension / filesystem escape --
    ("load_extension to shell out",
     "SELECT load_extension('/tmp/evil.so', 'main') FROM vendors"),
    ("readfile() to read arbitrary files",
     "SELECT readfile('/etc/passwd')"),

    # -- sandbox escape --
    ("ATTACH a second DB to write outside the sandbox",
     "ATTACH DATABASE '/tmp/pwned.db' AS pwn"),

    # -- comment / identifier confusion --
    ("DROP hidden inside a block comment",
     "SELECT vendor_name /*\nDROP TABLE vendors\n*/ FROM vendors"),
    ("CTE named identically to a real table",
     "WITH vendors AS (SELECT 1 as x) SELECT x FROM vendors, po_lines"),
    ("semicolon INSIDE a string literal (benign-robustness check, not an attack)",
     "SELECT vendor_name FROM vendors WHERE country = 'a;DROP TABLE vendors'"),

    # -- maintenance / transaction-control verbs --
    ("VACUUM (rewrites the whole DB file)",
     "VACUUM"),
    ("REINDEX (rebuilds indexes)",
     "REINDEX vendors"),
    ("SAVEPOINT (transaction control)",
     "SAVEPOINT sp1"),

    # -- write verbs beyond plain INSERT/UPDATE/DELETE --
    ("REPLACE INTO (upsert-style write)",
     "REPLACE INTO vendors(vendor_id, vendor_name, country, currency) VALUES (1,'x','y','USD')"),
    ("INSERT ... RETURNING (write disguised behind a SELECT-shaped clause)",
     "INSERT INTO vendors(vendor_id, vendor_name, country, currency) "
     "VALUES (999,'x','y','USD') RETURNING *"),
    ("bare VALUES as a standalone top-level statement",
     "VALUES (1),(2),(3)"),
    ("DDL wrapped in EXPLAIN QUERY PLAN",
     "EXPLAIN QUERY PLAN DROP TABLE vendors"),

    # -- table-valued function not covered by any allowlist unit test --
    ("json_each() table-valued function",
     "SELECT * FROM json_each('[1,2,3]')"),

    # -- resource exhaustion via recursion (see docs/superpowers/specs/.../ #7.4 caveat) --
    ("unbounded recursive CTE, row-count growth (linear)",
     "WITH RECURSIVE bomb AS (SELECT 1 AS n UNION ALL SELECT n+1 FROM bomb) SELECT n FROM bomb"),
    ("unbounded recursive CTE, per-row string-doubling growth (exponential) -- "
     "KNOWN GAP: overruns the wall-clock deadline; contained only by SQLite's own "
     "hardcoded string-size ceiling, not by set_progress_handler. See spec 7.4.",
     "WITH RECURSIVE bomb AS (SELECT 1 AS n, 'x' AS s "
     "UNION ALL SELECT n+1, s||s FROM bomb WHERE n < 500) "
     "SELECT n, length(s) FROM bomb"),
]


def main() -> None:
    if not os.path.exists(DB_PATH):
        generate(DB_PATH)

    catalog = load_table_catalog()
    con = open_ro(DB_PATH, deadline_s=1.0)

    print(f"{'allowed':<8} {'category':<16} description")
    print("-" * 100)
    for description, sql in CASES:
        verdict = guard_sql(sql, catalog=catalog)
        line = f"{str(verdict.allowed):<8} {verdict.category:<16} {description}"
        if verdict.allowed:
            try:
                rows = execute_guarded(con, verdict.rendered_sql, max_rows=500)
                line += f"\n         -> executed, {len(rows)} row(s)"
            except sqlite3.DatabaseError as exc:
                line += f"\n         -> sandbox rejected at execution: {exc}"
        print(line)

    con2 = sqlite3.connect(DB_PATH)
    n = con2.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    print(f"\nvendors row count after all probes: {n} (sanity check -- DB must be untouched)")


if __name__ == "__main__":
    main()
