"""Execution-accuracy comparator (master spec §8.2 / M3a spec §5).

Multiset comparison of row-tuples: rows sorted by a canonical key unless the
gold SQL has a top-level ORDER BY; floats compared at abs <= 1e-6; NULL-safe.

Known limitation (master spec §8.2, kill-listed in §12): a semantically
correct answer with extra or reordered COLUMNS counts as a mismatch. This is
documented, not worked around.

Also home to ``tables_in_sql``: table extraction with CTE-name subtraction,
shared by the golden-set validation test and the few-shot hit-rate metric.
Re-implements the guard's CTE-subtraction discipline rather than importing
``guard/parser.py`` internals (not a public API).
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp

FLOAT_TOL = 1e-6

# Sort-key float rounding: 6 dp, matched to FLOAT_TOL. Two values within
# tolerance but rounding to different keys can, in pathological ties, sort
# differently on each side; accepted (the pairwise compare still applies the
# true abs<=1e-6 rule).
_SORT_KEY_DECIMALS = 6


def gold_has_order_by(gold_sql: str) -> bool:
    """True iff the OUTERMOST statement orders its result. An ORDER BY inside
    a subquery/CTE does not constrain final row order."""
    expression = sqlglot.parse_one(gold_sql, dialect="sqlite")
    return expression.args.get("order") is not None


def tables_in_sql(sql: str) -> set[str]:
    expression = sqlglot.parse_one(sql, dialect="sqlite")
    cte_names = {cte.alias_or_name for cte in expression.find_all(exp.CTE)}
    return {t.name for t in expression.find_all(exp.Table)} - cte_names


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _sort_key(row: tuple) -> tuple:
    key = []
    for v in row:
        if v is None:
            key.append((0, ""))
        elif _is_number(v):
            key.append((1, round(float(v), _SORT_KEY_DECIMALS)))
        elif isinstance(v, str):
            key.append((2, v))
        else:
            key.append((3, repr(v)))
    return tuple(key)


def _values_equal(a: object, b: object, float_tol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if _is_number(a) and _is_number(b):
        return abs(float(a) - float(b)) <= float_tol
    return type(a) is type(b) and a == b


def _rows_equal(a: tuple, b: tuple, float_tol: float) -> bool:
    return len(a) == len(b) and all(
        _values_equal(x, y, float_tol) for x, y in zip(a, b)
    )


def exec_match(
    predicted_rows: list[tuple] | None,
    gold_rows: list[tuple],
    *,
    order_sensitive: bool,
    float_tol: float = FLOAT_TOL,
) -> bool:
    if predicted_rows is None:
        return False
    predicted = [tuple(r) for r in predicted_rows]
    gold = [tuple(r) for r in gold_rows]
    if len(predicted) != len(gold):
        return False
    if not order_sensitive:
        predicted = sorted(predicted, key=_sort_key)
        gold = sorted(gold, key=_sort_key)
    return all(_rows_equal(p, g, float_tol) for p, g in zip(predicted, gold))
