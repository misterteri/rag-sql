"""Guarded execution for the experimental candidates (M4 spec §4.3): thin
channel-remapping adapters over run_sql -- the sole DB boundary (master
spec §13.3), reused unmodified -- that read sql_b/sql_tb and write ONLY
the _b/_tb channels. No repair loop: a guard error, runtime error, or
empty result marks the candidate failed (compare_candidates/
resolve_candidates treat a non-None guard_error_b/tb as b_failed/
tb_failed); candidates never consume repair_count and can never touch
the primary sql/rows/guard_error channels.
"""

from __future__ import annotations

from agent.nodes.run_sql import run_sql
from agent.state import AgentState


def run_sql_b(state: AgentState, *, con=None, db_path: str = "data/db.sqlite") -> dict:
    result = run_sql({**state, "sql": state["sql_b"]}, con=con, db_path=db_path)
    return {"guard_error_b": result["guard_error"], "rows_b": result["rows"]}


def run_sql_tb(state: AgentState, *, con=None, db_path: str = "data/db.sqlite") -> dict:
    result = run_sql({**state, "sql": state["sql_tb"]}, con=con, db_path=db_path)
    return {"guard_error_tb": result["guard_error"], "rows_tb": result["rows"]}
