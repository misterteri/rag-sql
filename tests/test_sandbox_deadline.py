import sqlite3
import time
import pytest

from guard.sandbox import open_ro, execute_guarded


def test_runaway_cartesian_join_aborts_near_deadline(db_path):
    con = open_ro(db_path, deadline_s=0.5)
    runaway = (
        "SELECT COUNT(*) FROM price_quotations a, price_quotations b, "
        "po_lines c, receipt_history d"
    )
    start = time.monotonic()
    with pytest.raises(sqlite3.OperationalError) as e:
        execute_guarded(con, runaway, max_rows=1)
    elapsed = time.monotonic() - start
    assert "interrupted" in str(e.value).lower()
    assert elapsed < 3.0, f"aborted too late: {elapsed:.2f}s (deadline 0.5s)"


def test_fast_query_not_aborted(db_path):
    con = open_ro(db_path, deadline_s=5.0)
    rows = execute_guarded(con, "SELECT vendor_name FROM vendors LIMIT 5")
    assert len(rows) <= 5
