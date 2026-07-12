from unittest.mock import MagicMock

from agent.nodes.plan_first_sql import (
    PLAN_INSTRUCTIONS,
    PlanFirstDraft,
    _build_plan_prompt,
    plan_first_sql,
    tiebreak_sql,
)


def _draft(sql="SELECT vendor_name FROM vendors LIMIT 3"):
    return PlanFirstDraft(
        tables=["vendors"],
        joins="no joins needed",
        aggregations="none",
        filters="vendors.country = 'Taiwan'",
        output_columns="vendor_name",
        sql=sql,
    )


def _state():
    return {
        "question": "which vendors are in Taiwan?",
        # the direct candidate, present in real state -- must never leak
        # into the plan-first prompt (independence discipline, spec §5.4)
        "sql": "SELECT 999",
        "schema_cards": [
            {
                "table": "vendors",
                "card_text": "Table: vendors...\nJoins to price_quotations on vendor_id",
            }
        ],
        "grounded_values": [{"table": "vendors", "column": "country", "value": "Taiwan"}],
    }


def _fake_collection():
    fake = MagicMock()
    fake.query.return_value = {"metadatas": [[{"input": "q", "output": "SELECT 1"}]]}
    return fake


def test_plan_first_draft_emits_the_plan_before_the_sql():
    """Property-ordering mechanism (M4 spec §4.1): google-genai 2.0.0 builds
    the response schema's property_ordering from pydantic field order, so
    sql LAST is what makes this plan-FIRST. Do not reorder."""
    assert list(PlanFirstDraft.model_fields) == [
        "tables", "joins", "aggregations", "filters", "output_columns", "sql",
    ]


def test_prompt_contains_cards_values_examples_instructions_question():
    prompt = _build_plan_prompt(_state(), ["Q: q\nSQL: SELECT 1"])
    assert "Joins to price_quotations on vendor_id" in prompt  # relationships grounding
    assert "vendors.country = 'Taiwan'" in prompt
    assert "Q: q\nSQL: SELECT 1" in prompt
    assert PLAN_INSTRUCTIONS in prompt
    assert prompt.rstrip().endswith("Question: which vendors are in Taiwan?")


def test_prompt_never_contains_the_direct_candidates_sql():
    prompt = _build_plan_prompt(_state(), ["Q: q\nSQL: SELECT 1"])
    assert "SELECT 999" not in prompt


def test_plan_instructions_are_leakage_disciplined():
    """Generic instructions only -- no schema table names (the M3c
    OUTPUT_CONTRACT precedent; catalog-driven so it stays honest)."""
    from index.schema_cards import load_table_catalog

    lowered = PLAN_INSTRUCTIONS.lower()
    for table in load_table_catalog():
        assert table.lower() not in lowered


def test_plan_first_sql_returns_b_channels_only(make_fake_llm):
    fake_llm = make_fake_llm(_draft())

    result = plan_first_sql(_state(), llm=fake_llm, few_shot_collection=_fake_collection())

    assert result["sql_b"] == "SELECT vendor_name FROM vendors LIMIT 3"
    assert result["plan_b"] == {
        "tables": ["vendors"],
        "joins": "no joins needed",
        "aggregations": "none",
        "filters": "vendors.country = 'Taiwan'",
        "output_columns": "vendor_name",
    }
    # never sql/rows/guard_error -- the primary channels are untouchable here
    assert set(result) == {"sql_b", "plan_b", "llm_calls"}
    (entry,) = result["llm_calls"]
    assert entry["node"] == "plan_first_sql"
    assert entry["model"] == "gemini-2.5-flash"
    assert entry["latency_s"] >= 0.0


def test_tiebreak_prompt_is_byte_identical_to_plan_first_prompt(make_fake_llm):
    """Spec §5.4: the tie-breaker is a fresh sample of the SAME prompt --
    it sees neither candidate's SQL nor any result rows (no anchoring)."""
    plan_llm = make_fake_llm(_draft())
    tb_llm = make_fake_llm(_draft(sql="SELECT 2"))
    state = _state()

    plan_first_sql(state, llm=plan_llm, few_shot_collection=_fake_collection())
    result = tiebreak_sql(
        # NOTE: deliberately NOT "SELECT 1" -- the fixture's own few-shot
        # example legitimately embeds "SQL: SELECT 1" in every prompt by
        # design, so that literal can't double as the leakage probe here.
        {**state, "sql_b": "SELECT 4242", "rows_b": [(1,)]},
        llm=tb_llm,
        few_shot_collection=_fake_collection(),
    )

    assert tb_llm.calls[0] == plan_llm.calls[0]
    assert "SELECT 4242" not in tb_llm.calls[0]
    assert result["sql_tb"] == "SELECT 2"
    assert set(result) == {"sql_tb", "llm_calls"}
    assert result["llm_calls"][0]["node"] == "tiebreak_sql"


def test_plan_thinking_flag_selects_the_thinking_budget(monkeypatch, make_fake_llm):
    """Exp 8 (spec §6.1): plan_thinking=True -> PLAN_THINKING_BUDGET on the
    default-constructed client; False -> 0 (byte-identical baseline)."""
    import agent.nodes.plan_first_sql as mod

    captured = {}
    fake = make_fake_llm(_draft())

    def fake_get_structured_client(schema, *, model, thinking_budget=0):
        captured["model"] = model
        captured["thinking_budget"] = thinking_budget
        return fake

    monkeypatch.setattr(mod, "get_structured_client", fake_get_structured_client)

    plan_first_sql(_state(), few_shot_collection=_fake_collection(), plan_thinking=True)
    assert captured == {"model": "gemini-2.5-flash", "thinking_budget": 512}

    plan_first_sql(_state(), few_shot_collection=_fake_collection())
    assert captured["thinking_budget"] == 0
