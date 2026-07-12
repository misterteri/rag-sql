from agent.nodes.verify_result import ResultVerdict, verify_result


def _state(rows):
    return {
        "question": "which vendors are in Taiwan?",
        "sql": "SELECT vendor_name FROM vendors LIMIT 3",
        "rows": rows,
        "semantic_flag_count": 0,
    }


def test_aligned_verdict_keeps_feedback_none_and_counter_unchanged(make_fake_llm):
    fake_llm = make_fake_llm(ResultVerdict(verdict="aligned", reason=""))

    result = verify_result(_state([("Acme",), ("Globex",)]), llm=fake_llm)

    assert result["semantic_feedback"] is None
    assert result["semantic_flag_count"] == 0
    (entry,) = result["llm_calls"]
    assert entry["node"] == "verify_result"
    assert entry["model"] == "gemini-2.5-flash"
    assert entry["latency_s"] >= 0.0


def test_misaligned_verdict_sets_prefixed_feedback_and_increments_counter(make_fake_llm):
    fake_llm = make_fake_llm(
        ResultVerdict(verdict="misaligned", reason="the requested count column is missing")
    )

    result = verify_result(_state([("Acme",)]), llm=fake_llm)

    assert result["semantic_feedback"] == (
        "semantic_mismatch: the requested count column is missing"
    )
    assert result["semantic_flag_count"] == 1


def test_prompt_carries_question_sql_rowcount_and_a_capped_row_sample(make_fake_llm):
    fake_llm = make_fake_llm(ResultVerdict(verdict="aligned", reason=""))
    rows = [(i, f"v{i}") for i in range(25)]

    verify_result(_state(rows), llm=fake_llm)

    prompt = fake_llm.calls[0]
    assert "which vendors are in Taiwan?" in prompt
    assert "SELECT vendor_name FROM vendors LIMIT 3" in prompt
    assert "25 rows total" in prompt
    assert str(rows[9]) in prompt       # 10th row included...
    assert str(rows[10]) not in prompt  # ...11th is not (_ROW_SAMPLE = 10)
    # conservative-bias instruction is present verbatim
    assert 'Grade "misaligned" ONLY if' in prompt
