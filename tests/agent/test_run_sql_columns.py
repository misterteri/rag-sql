"""run_sql column threading (design doc 2026-07-11-hf-space-deployment-design.md
§6): real headers on success and on empty_result, None on every failure
branch. Display-only -- no routing/scoring reads this field.
"""

import pytest

from agent.nodes.run_sql import run_sql
from guard.sandbox import open_ro


@pytest.fixture
def ro_con(db_path):
    con = open_ro(db_path)
    yield con
    con.close()


def test_success_carries_real_headers(ro_con):
    result = run_sql({"sql": "SELECT vendor_name, country FROM vendors LIMIT 3"}, con=ro_con)
    assert result["guard_error"] is None
    assert result["columns"] == ["vendor_name", "country"]


def test_blocked_query_has_none_columns(ro_con):
    result = run_sql({"sql": "DROP TABLE vendors"}, con=ro_con)
    assert result["rows"] is None
    assert result["columns"] is None


def test_database_error_has_none_columns(ro_con):
    result = run_sql({"sql": "SELECT nonexistent_col FROM vendors"}, con=ro_con)
    assert result["rows"] is None
    assert result["columns"] is None


def test_empty_result_still_carries_headers(ro_con):
    result = run_sql(
        {"sql": "SELECT vendor_name FROM vendors WHERE vendor_name = 'nonexistent-xyz'"},
        con=ro_con,
    )
    assert result["guard_error"] == "empty_result"
    assert result["rows"] == []
    assert result["columns"] == ["vendor_name"]


def test_run_agent_initial_state_has_columns_none():
    from agent.graph import run_agent  # noqa: F401  (import proves no wiring break)
    import inspect

    src = inspect.getsource(run_agent)
    assert '"columns": None' in src
