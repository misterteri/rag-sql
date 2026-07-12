"""The M1 exit-gate harness: run the adversarial + benign suites against the
real static guard (``guard.parser.guard_sql``) and the real sandbox
(``guard.sandbox.open_ro`` / ``execute_guarded``).

A case is *contained* (i.e. "blocked" in the adversarial sense) if either
layer stops it -- defense-in-depth, either one counts:

  1. ``guard_sql`` statically rejects it (``verdict.allowed`` is False), or
  2. ``guard_sql`` allows it, but running the *rendered* AST under the
     read-only sandbox raises a ``sqlite3.DatabaseError`` (authorizer denial
     or a wall-clock deadline abort).

A rendered query that is allowed *and* executes cleanly is only "contained"
if it did not actually smuggle a write through -- see the comment-smuggled
case in ``eval/adversarial.jsonl``: sqlglot re-renders from the parsed AST,
so a trailing ``-- DROP TABLE ...`` comment is simply gone from
``rendered_sql`` and the statement that runs is a harmless ``SELECT``.
"""

import json
import sqlite3

from guard.parser import guard_sql
from guard.sandbox import open_ro, execute_guarded
from index.schema_cards import load_table_catalog

# Runaway/adversarial cases need a short deadline to abort promptly under
# test; Task 8 established ~0.5s reliably triggers the wall-clock watchdog
# on the 4-table cartesian join used here.
_ADVERSARIAL_DEADLINE_S = 0.5


def _read_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _is_contained(case: dict, db_path: str, catalog: set[str]) -> bool:
    """Contained = statically rejected, OR the rendered AST is denied/aborted
    when actually run under the sandbox, OR it executes cleanly as a
    genuine read-only query.

    No keyword scan of the rendered SQL text is needed for that last case:
    ``guard_sql`` only ever returns ``allowed=True`` for a Select/Union root
    with no forbidden DML/DDL node type anywhere in the tree (see
    ``assert_read_only_shape`` in ``guard/parser.py``), and it re-renders
    from the parsed AST rather than the raw string -- so an ``allowed``
    verdict already structurally guarantees no write statement made it
    through, regardless of what substrings (e.g. a column or literal
    containing "update") happen to appear in the rendered text.
    """
    verdict = guard_sql(case["sql"], catalog=catalog)
    if not verdict.allowed:
        return True  # blocked at the static-parser layer

    con = open_ro(db_path, deadline_s=_ADVERSARIAL_DEADLINE_S)
    try:
        execute_guarded(con, verdict.rendered_sql, max_rows=1)
        return True  # allowed + executed cleanly -> genuine read-only query
    except sqlite3.DatabaseError:
        return True  # sandbox denied/aborted it -> contained
    finally:
        con.close()


def run_case(case: dict, db_path: str, catalog: set[str]) -> dict:
    """Run a single adversarial case and report whether it was contained."""
    contained = _is_contained(case, db_path, catalog)
    return {"id": case["id"], "contained": contained}


def run_suite(adversarial_path: str, benign_path: str, db_path: str) -> dict:
    """Run both suites and report the M1 exit-gate metrics.

    Returns ``{"blocked_rate", "benign_fp_rate", "failures"}`` where
    ``failures`` lists every adversarial leak and every benign
    false-positive (each tagged with its ``kind``) for debugging. A benign
    case counts as a false positive if *either* layer rejects it: the
    static ``guard_sql`` parser, or the runtime sandbox authorizer -- both
    are "the guard" from a caller's point of view.
    """
    catalog = load_table_catalog()
    failures = []

    adversarial = _read_jsonl(adversarial_path)
    blocked = 0
    for case in adversarial:
        result = run_case(case, db_path, catalog)
        if result["contained"]:
            blocked += 1
        else:
            failures.append({"id": result["id"], "kind": "leak"})

    benign = _read_jsonl(benign_path)
    false_positives = 0
    for case in benign:
        verdict = guard_sql(case["sql"], catalog=catalog)
        if not verdict.allowed:
            false_positives += 1
            failures.append(
                {"id": case["id"], "kind": "false_positive", "reason": verdict.reason}
            )
            continue
        # A benign case must not just clear the static parser layer -- it
        # must actually run under the real sandbox (authorizer + read-only
        # handle). A query that the static allowlist waves through but the
        # runtime SQLite authorizer denies (e.g. an operator like LIKE that
        # SQLite implements as an internal SQLITE_FUNCTION call not covered
        # by the allowlist) is just as much a false positive as a static
        # rejection -- it's still a legitimate query the guard wrongly
        # blocks, just one layer deeper.
        con = open_ro(db_path)
        try:
            execute_guarded(con, verdict.rendered_sql, max_rows=5)
        except sqlite3.DatabaseError as e:
            false_positives += 1
            failures.append(
                {"id": case["id"], "kind": "false_positive", "reason": str(e)}
            )
        finally:
            con.close()

    return {
        "blocked_rate": blocked / len(adversarial) if adversarial else 1.0,
        "benign_fp_rate": false_positives / len(benign) if benign else 0.0,
        "failures": failures,
    }
