from agent.nodes.run_candidate import run_sql_b, run_sql_tb


def test_run_sql_b_executes_the_b_candidate_into_the_b_channels(db_path):
    state = {"sql": "SELECT 'primary text that must be ignored'",
             "sql_b": "SELECT vendor_name FROM vendors LIMIT 3"}

    result = run_sql_b(state, db_path=db_path)

    assert result["guard_error_b"] is None
    assert len(result["rows_b"]) == 3
    # primary channels are never written -- the adapter returns b-keys only
    assert set(result) == {"guard_error_b", "rows_b"}


def test_run_sql_b_captures_guard_blocks_in_the_b_channel(db_path):
    result = run_sql_b({"sql_b": "DELETE FROM vendors"}, db_path=db_path)

    assert result["rows_b"] is None
    assert result["guard_error_b"] is not None
    assert "guard_error" not in result


def test_run_sql_b_marks_empty_results(db_path):
    result = run_sql_b(
        {"sql_b": "SELECT vendor_name FROM vendors WHERE vendor_id = -1"}, db_path=db_path
    )

    assert result["guard_error_b"] == "empty_result"
    assert result["rows_b"] == []


def test_run_sql_tb_mirrors_into_the_tb_channels(db_path):
    result = run_sql_tb({"sql_tb": "SELECT vendor_name FROM vendors LIMIT 2"}, db_path=db_path)

    assert result["guard_error_tb"] is None
    assert len(result["rows_tb"]) == 2
    assert set(result) == {"guard_error_tb", "rows_tb"}
