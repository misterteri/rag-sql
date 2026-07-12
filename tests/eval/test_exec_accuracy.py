"""Master spec §10's mandated comparator cases: dup rows, NULLs, floats,
ORDER BY -- plus the M3a spec §5 edge cases (None predicted rows, extra
columns, mixed-type sort keys, CTE subtraction)."""

from eval.exec_accuracy import exec_match, gold_has_order_by, tables_in_sql


def test_duplicate_rows_are_multiset_not_set():
    assert not exec_match([("a",)], [("a",), ("a",)], order_sensitive=False)
    assert exec_match([("a",), ("a",)], [("a",), ("a",)], order_sensitive=False)


def test_order_insensitive_match_ignores_row_order():
    assert exec_match([(2,), (1,)], [(1,), (2,)], order_sensitive=False)


def test_order_sensitive_mismatch_on_reordered_rows():
    assert not exec_match([(2,), (1,)], [(1,), (2,)], order_sensitive=True)
    assert exec_match([(1,), (2,)], [(1,), (2,)], order_sensitive=True)


def test_nulls_match_nulls_only():
    assert exec_match([(None,)], [(None,)], order_sensitive=False)
    assert not exec_match([(None,)], [(0,)], order_sensitive=False)
    assert not exec_match([(None,)], [("",)], order_sensitive=False)


def test_float_tolerance_at_1e_minus_6():
    assert exec_match([(1.0000004,)], [(1.0,)], order_sensitive=False)
    assert not exec_match([(1.00001,)], [(1.0,)], order_sensitive=False)
    assert exec_match([(1,)], [(1.0,)], order_sensitive=False)  # int vs float is numeric


def test_mixed_type_rows_sort_without_raising():
    rows = [("a", None, 1.5), (None, "b", 2)]
    assert exec_match(list(reversed(rows)), rows, order_sensitive=False)


def test_row_count_mismatch_fails():
    assert not exec_match([(1,)], [(1,), (2,)], order_sensitive=False)


def test_none_predicted_rows_never_match():
    assert not exec_match(None, [(1,)], order_sensitive=False)
    assert not exec_match(None, [], order_sensitive=False)


def test_empty_vs_empty_matches():
    assert exec_match([], [], order_sensitive=False)


def test_extra_column_is_a_mismatch():
    assert not exec_match([(1, "x")], [(1,)], order_sensitive=False)


def test_string_vs_number_is_a_mismatch():
    assert not exec_match([("1",)], [(1,)], order_sensitive=False)


def test_gold_has_order_by_detects_outermost_only():
    assert gold_has_order_by("SELECT a FROM items ORDER BY a")
    assert not gold_has_order_by("SELECT a FROM items")
    assert not gold_has_order_by(
        "SELECT * FROM (SELECT a FROM items ORDER BY a LIMIT 3) sub"
    )


def test_gold_has_order_by_on_union():
    assert gold_has_order_by("SELECT a FROM items UNION SELECT a FROM items ORDER BY 1")


def test_tables_in_sql_subtracts_cte_names():
    sql = (
        "WITH t AS (SELECT vendor_id FROM vendors) "
        "SELECT t.vendor_id FROM t JOIN purchase_orders po ON po.vendor_id = t.vendor_id"
    )
    assert tables_in_sql(sql) == {"vendors", "purchase_orders"}
