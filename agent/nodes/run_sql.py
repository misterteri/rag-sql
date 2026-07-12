"""The one and only node that touches the database (spec §13.3). Thin
wrapper: guard_sql -> execute_guarded, the unmodified Phase-1 functions.
The agent decides *when/whether* to call this; it never decides *how*
SQL executes.
"""

from __future__ import annotations

import sqlite3

from guard.parser import guard_sql
from guard.sandbox import execute_guarded, open_ro


def run_sql(state: dict, *, con=None, db_path: str = "data/db.sqlite") -> dict:
    owns_connection = con is None
    if owns_connection:
        con = open_ro(db_path)
    try:
        verdict = guard_sql(state["sql"])
        if not verdict.allowed:
            return {
                "guard_error": f"{verdict.category}: {verdict.reason}",
                "rows": None,
                "columns": None,
            }

        try:
            rows, columns = execute_guarded(con, verdict.rendered_sql, with_columns=True)
        except sqlite3.DatabaseError as e:
            return {"guard_error": str(e), "rows": None, "columns": None}

        if not rows:
            return {"guard_error": "empty_result", "rows": [], "columns": columns}
        return {"guard_error": None, "rows": rows, "columns": columns}
    finally:
        if owns_connection:
            con.close()
