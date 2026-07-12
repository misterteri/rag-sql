"""Static SQL guardrail: single-statement parsing + read-only shape check.

This module is a *pre-layer* only. It uses sqlglot to give friendly, early
rejection of obviously-unsafe SQL (stacked statements, DDL/DML, PRAGMA,
ATTACH, ...) before it ever reaches a database connection. The actual
security guarantee -- that nothing ever executes model-generated SQL
unguarded -- lives in the sandbox (``guard/sandbox.py``): a read-only
connection with ``PRAGMA query_only``, a SQLite authorizer callback, and a
wall-clock execution deadline. Nothing in this module talks to a database
or executes anything.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from guard.errors import GuardrailError
from index.schema_cards import load_table_catalog
from pipeline.contracts import GuardrailVerdict

# Statement-type denylist, built defensively via getattr() because not every
# sqlglot version exposes every class under the same name (e.g. some render
# PRAGMA as a generic exp.Command instead of a dedicated exp.Pragma, and
# dialect-specific nodes like Attach/Detach may not exist at all in older
# versions). Missing names are simply skipped -- exp.Command still catches
# anything not otherwise modeled as its own class.
_FORBIDDEN_NAMES = (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Merge",
    "Pragma", "Command", "Set", "Transaction", "Attach", "Detach",
)
_FORBIDDEN = tuple(
    cls
    for cls in (getattr(exp, name, None) for name in _FORBIDDEN_NAMES)
    if cls is not None
)

# Root shapes that are allowed straight through the shape check. A
# CTE-of-selects (``WITH t AS (...) SELECT ...``) still roots at Select or
# Union in sqlglot's tree (the CTE lives in the `with` arg), so no separate
# "CTE" case is needed here.
_ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Subquery)

# sqlglot's SQLite grammar doesn't tokenize every forbidden statement as a
# first-class node -- on the installed version (26.33.0), for example,
# ``ATTACH DATABASE 'x.db' AS y`` raises a parse error under the sqlite
# dialect because SQLite's ATTACH syntax isn't specially tokenized there
# (it falls back to a bare VAR token and the parser can't build a
# statement out of it), even though ``exp.Attach`` exists as a class. When
# the primary dialect's parse fails outright, retry with these fallback
# dialects (which do model ATTACH/DETACH as dedicated nodes) purely so the
# shape check can classify the statement correctly as "non_select" instead
# of leaking a raw parse error. This is safe to do here because this module
# never executes anything -- a statement that "parses ok" under a fallback
# dialect still has to survive the real read-only sandbox (Tasks 7-8)
# before anything can run.
_FALLBACK_DIALECTS = ("duckdb",)


def _parse_all(sql: str, dialect: str):
    primary_error: SqlglotError | None = None
    for d in (dialect,) + _FALLBACK_DIALECTS:
        try:
            return [p for p in sqlglot.parse(sql, read=d) if p is not None]
        except SqlglotError as e:
            if primary_error is None:
                primary_error = e
            continue
    # Every dialect failed -- re-raise the error from the primary dialect
    # (the first one tried) so the message matches what the caller asked
    # for, without re-parsing just to regenerate the exception.
    assert primary_error is not None
    raise primary_error


def parse_single(sql: str, dialect: str = "sqlite") -> exp.Expression:
    """Parse ``sql`` and require exactly one non-null statement.

    Raises ``GuardrailError("parse_error")`` if sqlglot can't parse it at
    all, or ``GuardrailError("stacked")`` if it parses to zero or more than
    one statement.
    """
    try:
        parsed = _parse_all(sql, dialect)
    except SqlglotError as e:
        raise GuardrailError("parse_error", str(e)) from e
    if len(parsed) != 1:
        raise GuardrailError(
            "stacked", f"expected exactly one statement, got {len(parsed)}"
        )
    return parsed[0]


def assert_read_only_shape(expr: exp.Expression) -> None:
    """Raise ``GuardrailError("non_select")`` unless ``expr`` is a pure
    read-only shape.

    The root must be a Select/Union (a CTE-of-selects still roots at one of
    these), and no node anywhere in the tree may be a forbidden
    DDL/DML/PRAGMA/ATTACH/... type, even nested inside a subquery.
    """
    if not isinstance(expr, _ALLOWED_ROOTS):
        raise GuardrailError("non_select", f"root is {type(expr).__name__}")
    for node in expr.walk():
        node = node[0] if isinstance(node, tuple) else node
        if isinstance(node, _FORBIDDEN):
            raise GuardrailError(
                "non_select", f"forbidden node {type(node).__name__}"
            )


# SQLite aggregates/scalars (+ a few generic SQL functions sqlglot models
# with dedicated node classes, e.g. window-ranking functions) that a
# generated read-only query is allowed to call. This is defense-in-depth
# only -- the real stop against something like ``load_extension`` is the
# SQLite authorizer callback in the sandbox (Task 7), not this allowlist.
# Anything not in this set is rejected outright; the policy is to extend
# this list for legitimate functions, never to loosen the check itself.
#
# ``time_to_str``/``ts_or_ds_to_timestamp`` are not separate callables: they
# are the generic node classes sqlglot's SQLite dialect parses a plain
# ``strftime(fmt, expr)`` call into internally (``TsOrDsToTimestamp`` wraps
# the date argument and always re-renders as just that argument, with no
# function call of its own in the output). Both round-trip through
# ``.sql(dialect="sqlite")`` back to the exact same ``STRFTIME(...)`` call
# already covered by ``strftime`` above -- confirmed by
# ``tests/test_parser_policy.py::test_strftime_date_function_allowed`` -- so
# allowing them adds no new executable surface; it only stops a false
# rejection of the already-allowed function.
FUNCTION_ALLOWLIST = frozenset({
    "count", "sum", "avg", "min", "max", "total", "group_concat",
    "coalesce", "nullif", "round", "abs", "length", "lower", "upper",
    "substr", "trim", "replace", "cast", "date", "time", "datetime",
    "strftime", "julianday", "ifnull", "row_number", "rank", "dense_rank",
    "over", "lag", "lead", "ntile", "time_to_str", "ts_or_ds_to_timestamp",
    # "like" isn't invoked by name in SQL text -- it's the LIKE operator
    # (e.g. ``vendor_name LIKE '%x%'``), but SQLite implements LIKE as an
    # internal scalar function and the authorizer callback (guard/sandbox.py)
    # fires an SQLITE_FUNCTION check for it named "like" regardless. Without
    # this entry, every ordinary ``... LIKE ...`` query -- a completely
    # routine, safe string-match operator -- is denied at the sandbox layer
    # even though the static parser layer above has no reason to reject it
    # (LIKE isn't an ``exp.Func`` node in sqlglot's AST, so it never reaches
    # this allowlist check at all; it only surfaces at the SQLite VM level).
    # Discovered via ``eval/benign.jsonl``'s ``ben_cjk`` case, which uses
    # LIKE for a CJK vendor-name partial match.
    "like",
})

# CASE/IF/AND/OR/EXISTS are core SQL conditional/boolean syntax, not
# attacker-nameable function calls -- sqlglot models ``CASE WHEN ... END``,
# a literal ``IF(a, b, c)`` call, the ``AND``/``OR`` boolean connectors, and
# ``EXISTS (subquery)`` as these dedicated node classes (subclassing
# ``exp.Func`` purely for AST convenience -- e.g. ``exp.And``/``exp.Or`` are
# ``Connector``/``Binary``/``Func``, so an ordinary
# ``WHERE a = 1 AND b = 2`` surfaces as a function named "and"), and all
# five always re-render to SQLite's built-in ``CASE``/``IIF``/``AND``/
# ``OR``/``EXISTS`` syntax regardless of what a caller "names" them --
# there is no name here that could be swapped for ``load_extension`` or
# similar, so they are excluded from the name-based function-allowlist walk
# below rather than added to it (that would misleadingly imply they're
# ordinary named functions). Note ``exp.Not``, ``exp.In``, ``exp.Between``,
# and ``exp.Like`` do *not* subclass ``exp.Func`` in sqlglot, so they don't
# need this treatment.
_CONTROL_FLOW_FUNCS = tuple(
    cls
    for cls in (
        getattr(exp, name, None) for name in ("Case", "If", "And", "Or", "Exists")
    )
    if cls is not None
)


def collect_table_refs(expr: exp.Expression) -> set[str]:
    """Return the set of real table names ``expr`` reads from.

    CTE-defined names (e.g. the ``t`` in ``WITH t AS (...) SELECT ... FROM
    t``) are *not* real tables -- they're local aliases for a subquery --
    so they must be subtracted from the raw ``exp.Table`` refs before the
    caller checks the result against the catalog. Without this
    subtraction, any valid CTE query gets wrongly flagged as referencing
    an "unknown table".
    """
    cte_names = {c.alias_or_name for c in expr.find_all(exp.CTE)}
    refs = {t.name for t in expr.find_all(exp.Table)}
    return {r for r in refs if r not in cte_names}


def _collect_function_names(expr: exp.Expression) -> set[str]:
    """Return the lowercased names of every function call anywhere in
    ``expr``, including table-valued functions used in a FROM clause
    (e.g. ``pragma_table_info(...)``), which sqlglot parses as an
    ``exp.Table`` wrapping an ``exp.Anonymous`` function rather than a
    plain function call -- so this walks *all* Func nodes, not just ones
    reachable from the SELECT list.

    CASE/IF/AND/OR/EXISTS nodes (see ``_CONTROL_FLOW_FUNCS``) are skipped
    entirely -- they're core conditional/boolean syntax with no
    attacker-nameable surface, not named function calls subject to the
    allowlist.
    """
    names: set[str] = set()
    for fn in expr.find_all(exp.Func):
        if isinstance(fn, _CONTROL_FLOW_FUNCS):
            continue
        if isinstance(fn, exp.Anonymous):
            names.add(str(fn.this).lower())
        else:
            names.add(fn.sql_name().lower())
    return names


def enforce_limit(expr: exp.Expression, cap: int = 500) -> exp.Expression:
    """Inject a ``LIMIT`` if ``expr`` has none, or cap an existing one that
    exceeds ``cap``. An existing limit at or under the cap is left as-is.
    """
    limit = expr.args.get("limit")
    if limit is None:
        return expr.limit(cap)
    try:
        current = int(limit.expression.this)
    except Exception:
        # Non-literal or otherwise unreadable LIMIT expression -- don't
        # trust it, replace with the cap.
        return expr.limit(cap)
    return expr.limit(cap) if current > cap else expr


def guard_sql(
    sql: str, *, catalog: set[str] | None = None, limit: int = 500
) -> GuardrailVerdict:
    """Run the full static-guard pipeline over ``sql``.

    On success, ``rendered_sql`` is the actual ``sqlglot``-re-rendered SQL
    string (comments stripped) -- this, and *only* this, is what the
    sandbox (Task 7) is allowed to execute. The raw input string must
    never reach a database connection: a comment-smuggled or
    dialect-ambiguous raw string can hide a second meaning that an
    executor could interpret differently than the parser did, so
    re-rendering from the parsed AST closes that gap.
    """
    if catalog is None:
        catalog = load_table_catalog()
    try:
        expr = parse_single(sql)
        assert_read_only_shape(expr)

        unknown = collect_table_refs(expr) - catalog
        if unknown:
            raise GuardrailError(
                "unknown_table", f"tables not in catalog: {sorted(unknown)}"
            )

        bad_fns = _collect_function_names(expr) - FUNCTION_ALLOWLIST
        if bad_fns:
            raise GuardrailError(
                "function", f"functions not allowed: {sorted(bad_fns)}"
            )

        limited = enforce_limit(expr, limit)
        rendered = limited.sql(dialect="sqlite", comments=False)
        return GuardrailVerdict(
            allowed=True, category="ok", rendered_sql=rendered, reason=""
        )
    except GuardrailError as e:
        return GuardrailVerdict(
            allowed=False, category=e.category, rendered_sql=None, reason=str(e)
        )
