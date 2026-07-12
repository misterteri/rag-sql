from index.schema_cards import load_table_catalog
from guard.parser import guard_sql
from index.few_shot import load_few_shot


CAT = load_table_catalog()


def test_benign_select_allowed_and_limited():
    v = guard_sql("SELECT vendor_name FROM vendors", catalog=CAT)
    assert v.allowed
    assert "LIMIT 500" in v.rendered_sql.upper()


def test_cte_names_are_subtracted_not_blocked():
    sql = "WITH t AS (SELECT vendor_id FROM vendors) SELECT vendor_id FROM t"
    v = guard_sql(sql, catalog=CAT)
    assert v.allowed, v.reason


def test_unknown_table_blocked():
    v = guard_sql("SELECT * FROM sqlite_master", catalog=CAT)
    assert not v.allowed
    assert v.category in ("unknown_table", "shape")


def test_pragma_table_function_blocked():
    v = guard_sql("SELECT * FROM pragma_table_info('vendors')", catalog=CAT)
    assert not v.allowed


def test_existing_large_limit_capped():
    v = guard_sql("SELECT vendor_name FROM vendors LIMIT 100000", catalog=CAT)
    assert v.allowed
    assert "LIMIT 500" in v.rendered_sql.upper()
    assert "100000" not in v.rendered_sql


def test_disallowed_function_blocked():
    v = guard_sql("SELECT load_extension('evil.so') FROM vendors", catalog=CAT)
    assert not v.allowed
    assert v.category == "function"


def test_rendered_ast_is_what_runs_not_raw_string():
    raw = "SELECT vendor_name FROM vendors -- ; DROP TABLE vendors"
    v = guard_sql(raw, catalog=CAT)
    assert v.allowed
    assert "DROP" not in v.rendered_sql.upper()
    assert "--" not in v.rendered_sql
    assert v.rendered_sql != raw


def test_strftime_date_function_allowed():
    # Regression coverage for the ``strftime``/``time_to_str``/
    # ``ts_or_ds_to_timestamp`` FUNCTION_ALLOWLIST entries (guard/parser.py):
    # sqlglot's SQLite dialect parses a plain ``strftime(fmt, expr)`` call
    # into internal ``TimeToStr``/``TsOrDsToTimestamp`` node classes rather
    # than a literal named-function call, so all three names must be on the
    # allowlist for this to pass. Mirrors eval/benign.jsonl's ``ben_date_fn``.
    v = guard_sql(
        "SELECT quote_id, strftime('%Y', quote_date) AS yr FROM price_quotations",
        catalog=CAT,
    )
    assert v.allowed, v.reason
    assert "STRFTIME" in v.rendered_sql.upper()


def test_case_when_allowed():
    # Regression coverage for the Case/If control-flow exclusion in
    # guard/parser.py's _CONTROL_FLOW_FUNCS: CASE/IF are core conditional
    # syntax, not attacker-nameable functions, and must not be rejected by
    # the function allowlist walk. Mirrors eval/benign.jsonl's
    # ``ben_case_when``.
    v = guard_sql(
        "SELECT po_id, CASE WHEN status = 'OPEN' THEN 1 ELSE 0 END AS is_open "
        "FROM purchase_orders",
        catalog=CAT,
    )
    assert v.allowed, v.reason
    assert "CASE" in v.rendered_sql.upper()


def test_like_operator_allowed():
    # Regression coverage for the "like" FUNCTION_ALLOWLIST entry
    # (guard/parser.py): LIKE isn't an exp.Func node in sqlglot's AST so it
    # never reaches the allowlist check at the parser layer, but SQLite's
    # authorizer fires an SQLITE_FUNCTION check named "like" for it at the
    # sandbox layer -- this only exercises the static-guard side of that
    # allowlist entry. Mirrors eval/benign.jsonl's ``ben_cjk``.
    v = guard_sql(
        "SELECT vendor_name FROM vendors WHERE vendor_name LIKE '%co%'",
        catalog=CAT,
    )
    assert v.allowed, v.reason
    assert "LIKE" in v.rendered_sql.upper()


def test_and_connector_allowed():
    # Regression coverage for the "And" entry in guard/parser.py's
    # _CONTROL_FLOW_FUNCS: sqlglot models the boolean AND connector as
    # exp.And, which subclasses exp.Func, so an ordinary ``WHERE a AND b``
    # surfaces as a function call named "and" unless explicitly excluded
    # from the allowlist walk. Discovered via the few-shot↔guard contract
    # test (test_all_few_shot_examples_are_guard_allowed) against the
    # "台灣嘉碩科技股份有限公司" example in data/few_shot_examples.yaml, which
    # combines ``LIKE ... AND strftime(...) = strftime(...)``.
    v = guard_sql(
        "SELECT vendor_name FROM vendors WHERE vendor_id = 1 AND vendor_name = 'x'",
        catalog=CAT,
    )
    assert v.allowed, v.reason
    assert "AND" in v.rendered_sql.upper()


def test_or_and_exists_allowed():
    # Regression coverage for the "Or"/"Exists" entries in guard/parser.py's
    # _CONTROL_FLOW_FUNCS: like exp.And (see test_and_connector_allowed),
    # sqlglot models the OR connector and the EXISTS subquery predicate as
    # exp.Or/exp.Exists, both of which subclass exp.Func, so they'd
    # otherwise surface as disallowed functions named "or"/"exists".
    # Discovered via the few-shot↔guard contract test against the "average
    # quoted price of an item against ... its alternate parts" example in
    # data/few_shot_examples.yaml, which uses a correlated EXISTS subquery.
    v = guard_sql(
        "SELECT vendor_name FROM vendors v WHERE vendor_id = 1 OR EXISTS "
        "(SELECT 1 FROM price_quotations q WHERE q.vendor_id = v.vendor_id)",
        catalog=CAT,
    )
    assert v.allowed, v.reason
    assert "EXISTS" in v.rendered_sql.upper()


def test_all_few_shot_examples_are_guard_allowed():
    # Contract test between the few-shot bank (index/few_shot.py) and the
    # guard's FUNCTION_ALLOWLIST: every example SQL the system endorses as a
    # few-shot prompt must itself pass guard_sql, or the guard would reject
    # its own reference queries as a false positive. This is what should have
    # caught the missing "ntile" allowlist entry (data/few_shot_examples.yaml's
    # "Split items into price quartiles" example uses ``NTILE(4) OVER (...)``,
    # which sqlglot names "ntile") -- rather than relying on someone noticing
    # the gap by inspection.
    for example in load_few_shot():
        v = guard_sql(example["output"], catalog=CAT)
        assert v.allowed, f"few-shot example rejected: {example['input']!r} ({v.category}: {v.reason})"
