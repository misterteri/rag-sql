from agent.nodes.compare_candidates import (
    _results_agree,
    compare_candidates,
    resolve_candidates,
)


def test_results_agree_is_multiset_float_tolerant_and_null_safe():
    assert _results_agree([(1, "a"), (2, None)], [(2, None), (1, "a")])  # permuted rows
    assert _results_agree([(1.0000001,)], [(1.0,)])                      # within 1e-6
    assert not _results_agree([(1.01,)], [(1.0,)])                       # beyond tolerance
    assert not _results_agree([(1, "a")], [(1, "a"), (1, "a")])          # multiset counts
    assert not _results_agree([(1, "a")], [(1,)])                        # column shape is strict
    assert not _results_agree(None, [(1,)])
    assert not _results_agree([(1,)], None)


def test_compare_marks_b_failed_on_any_guard_error_b():
    for err in ("policy: DML statement", "empty_result", "no such column: x"):
        result = compare_candidates({"guard_error_b": err, "rows": [(1,)], "rows_b": []})
        assert result == {"candidate_agreement": "b_failed", "selected_candidate": "direct"}


def test_compare_marks_agreement_and_ships_direct():
    result = compare_candidates(
        {"guard_error_b": None, "rows": [(1, "a"), (2, "b")], "rows_b": [(2, "b"), (1, "a")]}
    )
    assert result == {"candidate_agreement": "agree", "selected_candidate": "direct"}


def test_compare_marks_disagreement_and_leaves_selection_open():
    result = compare_candidates({"guard_error_b": None, "rows": [(1,)], "rows_b": [(2,)]})
    assert result == {"candidate_agreement": "disagree", "selected_candidate": None}


def test_resolve_ships_candidate_b_when_tiebreaker_reproduces_it():
    result = resolve_candidates(
        {
            "guard_error_tb": None,
            "sql": "SELECT direct", "rows": [(1,)],
            "sql_b": "SELECT b", "rows_b": [(2,), (3,)],
            "rows_tb": [(3,), (2,)],
        }
    )
    assert result == {
        "tiebreak_match": "plan_first",
        "selected_candidate": "plan_first",
        "sql": "SELECT b",
        "rows": [(2,), (3,)],
    }


def test_resolve_keeps_direct_when_tiebreaker_matches_direct():
    result = resolve_candidates(
        {
            "guard_error_tb": None,
            "sql": "SELECT direct", "rows": [(1,)],
            "sql_b": "SELECT b", "rows_b": [(2,)],
            "rows_tb": [(1,)],
        }
    )
    assert result == {"tiebreak_match": "direct", "selected_candidate": "direct"}


def test_resolve_falls_back_to_direct_on_three_way_disagreement():
    result = resolve_candidates(
        {
            "guard_error_tb": None,
            "sql": "SELECT direct", "rows": [(1,)],
            "sql_b": "SELECT b", "rows_b": [(2,)],
            "rows_tb": [(3,)],
        }
    )
    assert result == {"tiebreak_match": "neither", "selected_candidate": "direct"}


def test_resolve_falls_back_to_direct_when_tiebreaker_failed():
    result = resolve_candidates(
        {
            "guard_error_tb": "empty_result",
            "sql": "SELECT direct", "rows": [(1,)],
            "sql_b": "SELECT b", "rows_b": [(2,)],
            "rows_tb": [],
        }
    )
    assert result == {"tiebreak_match": "tb_failed", "selected_candidate": "direct"}


def test_neither_function_ever_writes_guard_error():
    compare_result = compare_candidates(
        {"guard_error_b": None, "rows": [(1,)], "rows_b": [(2,)]}
    )
    resolve_result = resolve_candidates(
        {
            "guard_error_tb": None,
            "sql": "d", "rows": [(1,)],
            "sql_b": "b", "rows_b": [(2,)],
            "rows_tb": [(2,)],
        }
    )
    assert "guard_error" not in compare_result
    assert "guard_error" not in resolve_result
