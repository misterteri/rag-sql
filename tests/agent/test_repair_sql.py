from agent.nodes.repair_sql import SqlRepair, repair_sql


def test_repair_sql_drafts_a_fix_and_increments_repair_count(make_fake_llm):
    fake_llm = make_fake_llm(SqlRepair(sql="SELECT vendor_name FROM vendors LIMIT 5"))

    state = {
        "question": "which vendors are in Taiwan?",
        "sql": "SELECT vendor_name FROM vendors LIMIT 5; DROP TABLE vendors",
        "guard_error": "stacked: expected exactly one statement, got 2",
        "repair_count": 0,
    }

    result = repair_sql(state, llm=fake_llm)

    assert result["sql"] == "SELECT vendor_name FROM vendors LIMIT 5"
    assert result["guard_error"] is None
    assert result["repair_count"] == 1
    (entry,) = result["llm_calls"]
    assert entry["node"] == "repair_sql"
    assert entry["model"] == "gemini-2.5-flash"
    prompt = fake_llm.calls[0]
    assert "stacked: expected exactly one statement, got 2" in prompt


def test_repair_prompt_is_unchanged_when_guard_error_present(make_fake_llm):
    """Baseline invariance (M3c spec §5.2): guard_error path renders exactly
    today's prompt, even with semantic_feedback also set (guard wins)."""
    fake_llm = make_fake_llm(SqlRepair(sql="SELECT 1"))
    state = {
        "question": "q?",
        "sql": "SELECT 2",
        "guard_error": "policy: DML",
        "semantic_feedback": "semantic_mismatch: should never appear",
        "repair_count": 0,
    }

    result = repair_sql(state, llm=fake_llm)

    expected_prompt = (
        "Question: q?\n"
        "Previous SQL: SELECT 2\n"
        "Error: policy: DML\n"
        "Write a corrected single read-only SQLite SELECT (or CTE-of-SELECT) statement "
        "that fixes this error."
    )
    assert fake_llm.calls[0] == expected_prompt
    assert result["semantic_feedback"] is None


def test_repair_uses_semantic_feedback_when_guard_error_is_none(make_fake_llm):
    fake_llm = make_fake_llm(SqlRepair(sql="SELECT category, COUNT(*) FROM t GROUP BY category"))
    state = {
        "question": "q?",
        "sql": "SELECT category FROM t",
        "guard_error": None,
        "semantic_feedback": "semantic_mismatch: the requested count column is missing",
        "repair_count": 1,
    }

    result = repair_sql(state, llm=fake_llm)

    assert "semantic_mismatch: the requested count column is missing" in fake_llm.calls[0]
    assert result["semantic_feedback"] is None
    assert result["guard_error"] is None
    assert result["repair_count"] == 2
