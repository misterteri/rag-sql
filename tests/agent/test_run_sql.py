import sqlite3

import pytest

from agent.nodes.run_sql import run_sql
from guard.sandbox import open_ro


@pytest.fixture
def ro_con(db_path):
    con = open_ro(db_path)
    yield con
    con.close()


def test_run_sql_executes_a_valid_query(ro_con):
    result = run_sql({"sql": "SELECT vendor_name FROM vendors LIMIT 3"}, con=ro_con)

    assert result["guard_error"] is None
    assert len(result["rows"]) == 3


def test_run_sql_reports_the_guard_category_on_block(ro_con):
    result = run_sql({"sql": "DROP TABLE vendors"}, con=ro_con)

    assert result["rows"] is None
    assert result["guard_error"].startswith("non_select:")


def test_run_sql_reports_empty_result(ro_con):
    result = run_sql(
        {"sql": "SELECT vendor_name FROM vendors WHERE vendor_name = 'nonexistent-xyz'"},
        con=ro_con,
    )

    assert result["guard_error"] == "empty_result"
    assert result["rows"] == []
