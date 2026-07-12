import sqlite3

import pytest

from guard.sandbox import open_ro, execute_guarded


def test_readonly_select_returns_rows(db_path):
    con = open_ro(db_path)
    rows = execute_guarded(con, "SELECT vendor_name FROM vendors LIMIT 500")
    assert rows and len(rows) <= 500


def test_write_denied_by_ro_handle(db_path):
    # The authorizer denies SQLITE_CREATE_TABLE outright (it's not in the
    # SELECT/READ/FUNCTION/RECURSIVE allow-set, so it falls into the
    # default-deny branch) *before* SQLite ever reaches the point of
    # checking the read-only file handle. That raises sqlite3.DatabaseError
    # ("not authorized"), which is the direct superclass of
    # sqlite3.OperationalError (the class raised if the authorizer had
    # instead allowed the statement through to the mode=ro/query_only
    # write check, "attempt to write a readonly database"). Asserting on
    # DatabaseError covers both real denial paths and confirms the write
    # is genuinely rejected either way.
    con = open_ro(db_path)
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("CREATE TABLE hax(x int)")


def test_sqlite_master_read_denied(db_path):
    con = open_ro(db_path)
    with pytest.raises(sqlite3.DatabaseError):
        execute_guarded(con, "SELECT name FROM sqlite_master")


def test_pragma_denied(db_path):
    con = open_ro(db_path)
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("PRAGMA table_info(vendors)")


def test_disallowed_function_denied(db_path):
    con = open_ro(db_path)
    with pytest.raises(sqlite3.DatabaseError):
        execute_guarded(con, "SELECT load_extension('x') FROM vendors")


def test_recursive_cte_allowed(db_path):
    con = open_ro(db_path)
    rows = execute_guarded(
        con,
        "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM c WHERE n<5) SELECT n FROM c",
    )
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5]


def test_max_rows_capped(db_path):
    con = open_ro(db_path)
    rows = execute_guarded(con, "SELECT vendor_name FROM vendors LIMIT 500", max_rows=10)
    assert len(rows) <= 10


def test_executescript_not_used(db_path):
    # On this Python/SQLite build, cursor.execute() with a multi-statement
    # string raises sqlite3.ProgrammingError ("You can only execute one
    # statement at a time."), not sqlite3.Warning -- the two are unrelated
    # branches of the exception hierarchy (Warning is not an ancestor of
    # ProgrammingError). ProgrammingError is in fact a harder guarantee
    # than a mere warning that stacked statements are rejected.
    con = open_ro(db_path)
    with pytest.raises(sqlite3.ProgrammingError):
        execute_guarded(con, "SELECT 1; SELECT 2")
