"""Column-capture regression tests for execute_guarded (design doc
2026-07-11-hf-space-deployment-design.md §6). The default call must stay
byte-compatible with every pre-existing caller; with_columns=True is the
one new, opt-in shape run_sql uses so the Space can show real headers.
"""

import pytest

from guard.parser import guard_sql
from guard.sandbox import execute_guarded, open_ro


@pytest.fixture
def ro_con(db_path):
    con = open_ro(db_path)
    yield con
    con.close()


def _rendered(sql: str) -> str:
    verdict = guard_sql(sql)
    assert verdict.allowed, verdict.reason
    return verdict.rendered_sql


def test_default_call_shape_unchanged(ro_con):
    rows = execute_guarded(ro_con, _rendered("SELECT vendor_name FROM vendors LIMIT 3"))
    assert isinstance(rows, list)
    assert len(rows) == 3
    assert isinstance(rows[0], tuple)


def test_with_columns_returns_rows_and_headers(ro_con):
    rows, columns = execute_guarded(
        ro_con,
        _rendered("SELECT vendor_name, country FROM vendors LIMIT 3"),
        with_columns=True,
    )
    assert len(rows) == 3
    assert columns == ["vendor_name", "country"]


def test_with_columns_respects_alias_names(ro_con):
    _, columns = execute_guarded(
        ro_con,
        _rendered("SELECT COUNT(*) AS vendor_count FROM vendors"),
        with_columns=True,
    )
    assert columns == ["vendor_count"]


def test_zero_row_select_still_carries_headers(ro_con):
    rows, columns = execute_guarded(
        ro_con,
        _rendered("SELECT vendor_name, country FROM vendors WHERE vendor_name = 'nonexistent-xyz'"),
        with_columns=True,
    )
    assert rows == []
    assert columns == ["vendor_name", "country"]


def test_with_columns_still_caps_rows(ro_con):
    rows, _ = execute_guarded(
        ro_con, _rendered("SELECT item_id FROM items"), max_rows=7, with_columns=True
    )
    assert len(rows) == 7
