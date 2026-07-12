"""The real security boundary: a read-only SQLite handle plus a per-action
authorizer callback.

Everything in ``guard/parser.py`` is defense-in-depth -- friendly, early
rejection via static sqlglot analysis. This module is what actually decides
whether a query can touch the database: an OS-level read-only file handle
(``mode=ro``), ``PRAGMA query_only``, and a SQLite authorizer that allows
only ``SELECT`` / non-``sqlite_*`` table reads / allowlisted functions /
recursive CTEs, denying everything else (ATTACH, DETACH, PRAGMA, writes, and
any action code not explicitly recognized).
"""

import sqlite3
import time

from guard.parser import FUNCTION_ALLOWLIST

_PROGRESS_OPS = 2000  # invoke the progress callback roughly every N VM ops


class _ROConnection(sqlite3.Connection):
    """``sqlite3.Connection`` subclass used only so ``open_ro`` can stash
    ``_deadline_s`` on the connection object -- the stock ``sqlite3.Connection``
    is a C-extension type with no ``__dict__`` and rejects arbitrary attribute
    assignment; a plain Python subclass gets one for free.
    """


def _authorizer(action, arg1, arg2, db_name, trigger):
    """SQLite authorizer callback: default-deny, precise allow-set.

    Allowed: SQLITE_SELECT, SQLITE_READ (except sqlite_master/sqlite_*
    table reads), SQLITE_FUNCTION (name-filtered against
    ``guard.parser.FUNCTION_ALLOWLIST``), SQLITE_RECURSIVE (required for
    recursive CTEs -- without this, ``WITH RECURSIVE`` queries are denied
    outright). Everything else -- ATTACH, DETACH, PRAGMA, and any action
    code this function doesn't recognize -- is SQLITE_DENY.
    """
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        table = arg1 or ""
        if table == "sqlite_master" or table.startswith("sqlite_"):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        fn = (arg2 or "").lower()  # for FUNCTION, arg2 is the function name
        return sqlite3.SQLITE_OK if fn in FUNCTION_ALLOWLIST else sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_RECURSIVE:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY  # ATTACH / DETACH / PRAGMA / everything else


def open_ro(db_path: str, *, deadline_s: float = 5.0) -> sqlite3.Connection:
    """Open a fresh, read-only connection to ``db_path``.

    Callers must open a new connection per request -- the authorizer is
    installed once at connection-open time and connections are cheap for
    SQLite, so there's no reason to share or pool them across requests.

    ``deadline_s`` is stashed on the connection and armed per-call by
    ``execute_guarded`` via ``set_progress_handler`` -- see there for why
    this is a wall-clock deadline rather than a cross-thread ``interrupt()``
    watchdog.
    """
    con = sqlite3.connect(
        f"file:{db_path}?mode=ro", uri=True, factory=_ROConnection
    )  # OS-level read-only handle
    con.execute("PRAGMA query_only=ON")  # belt-and-suspenders (runs before the authorizer is installed)
    con.set_authorizer(_authorizer)  # per-action boundary
    con._deadline_s = deadline_s  # stashed for execute_guarded to arm per call
    return con


def execute_guarded(
    con: sqlite3.Connection,
    rendered_sql: str,
    *,
    max_rows: int = 500,
    with_columns: bool = False,
) -> list[tuple] | tuple[list[tuple], list[str]]:
    """Execute a single statement and return at most ``max_rows`` rows.

    ``rendered_sql`` must be the sqlglot-re-rendered SQL from
    ``guard.parser.guard_sql``, never a raw model-generated string.
    ``cursor.execute`` (not ``executescript``) enforces single-statement
    execution, and ``fetchmany`` (not ``fetchall``) caps memory/row count
    even when the query itself lacks (or lies about) a LIMIT.

    A wall-clock deadline is armed via ``set_progress_handler``: SQLite
    calls the handler roughly every ``_PROGRESS_OPS`` VM instructions, and a
    non-zero return aborts the *currently running* statement with
    ``sqlite3.OperationalError`` ("interrupted"). This is deliberately a
    single-threaded, CPU-bound-safe, portable mechanism -- not a cross-thread
    ``con.interrupt()`` watchdog -- per spec Sec 6/7.4. The handler is
    disarmed in ``finally`` so it never leaks into a later call on the same
    connection.

    ``with_columns=False`` (the default) returns exactly the historical
    ``list[tuple]`` shape -- every pre-existing caller is byte-compatible.
    ``with_columns=True`` additionally returns the result's column names
    from ``cursor.description`` (populated for any SELECT even when zero
    rows come back), as ``(rows, columns)`` -- added for the UI/Space
    milestone (design doc 2026-07-11-hf-space-deployment-design.md §6) so
    the demo's results table can show real headers. Display-only: nothing
    security-relevant changes on either path.
    """
    deadline = time.monotonic() + getattr(con, "_deadline_s", 5.0)

    def _watchdog():
        return 1 if time.monotonic() > deadline else 0  # non-zero -> abort (single-threaded)

    con.set_progress_handler(_watchdog, _PROGRESS_OPS)
    try:
        cur = con.cursor()
        cur.execute(rendered_sql)  # single statement only, never executescript
        rows = cur.fetchmany(max_rows)
        if with_columns:
            return rows, [d[0] for d in (cur.description or [])]
        return rows
    finally:
        con.set_progress_handler(None, 0)  # disarm -- must not leak into the next call
