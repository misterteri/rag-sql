from unittest.mock import MagicMock

from agent.nodes.generate_sql import SqlDraft, generate_sql


def test_generate_sql_returns_the_drafted_sql(make_fake_llm):
    fake_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 5"))
    fake_collection = MagicMock()
    fake_collection.query.return_value = {
        "metadatas": [
            [{"input": "which vendors are active?", "output": "SELECT * FROM vendors WHERE active = 1"}]
        ]
    }

    state = {
        "question": "which vendors are in Taiwan?",
        "schema_cards": [{"table": "vendors", "card_text": "Table: vendors..."}],
        "grounded_values": [{"table": "vendors", "column": "country", "value": "Taiwan"}],
    }

    result = generate_sql(state, llm=fake_llm, few_shot_collection=fake_collection)

    assert result["sql"] == "SELECT vendor_name FROM vendors LIMIT 5"
    (entry,) = result["llm_calls"]
    assert entry["node"] == "generate_sql"
    assert entry["model"] == "gemini-2.5-flash"
    assert entry["latency_s"] >= 0.0
    prompt = fake_llm.calls[0]
    assert "which vendors are in Taiwan?" in prompt
    assert "Table: vendors" in prompt
    assert "Taiwan" in prompt
    assert "which vendors are active?" in prompt
    assert "SELECT * FROM vendors WHERE active = 1" in prompt


def _contract_state():
    return {
        "question": "which vendors are in Taiwan?",
        "schema_cards": [{"table": "vendors", "card_text": "Table: vendors..."}],
        "grounded_values": [{"table": "vendors", "column": "country", "value": "Taiwan"}],
    }


def test_prompt_without_contract_is_byte_identical_to_baseline():
    """M3c spec §4 baseline invariance: toggle OFF renders exactly today's
    prompt -- the literal below IS the shipped baseline format."""
    from agent.nodes.generate_sql import _build_prompt

    docs = ["Q: which vendors are active?\nSQL: SELECT * FROM vendors WHERE active = 1"]
    expected = (
        "Schema cards:\nTable: vendors...\n\n"
        "Known real column values:\nvendors.country = 'Taiwan'\n\n"
        "Few-shot examples:\nQ: which vendors are active?\nSQL: SELECT * FROM vendors WHERE active = 1\n\n"
        "Question: which vendors are in Taiwan?\n"
        "Write a single read-only SQLite SELECT (or CTE-of-SELECT) statement that answers it."
    )
    assert _build_prompt(_contract_state(), docs) == expected
    assert _build_prompt(_contract_state(), docs, output_contract=False) == expected


def test_prompt_with_contract_contains_the_block_once_before_the_question():
    from agent.nodes.generate_sql import OUTPUT_CONTRACT, _build_prompt

    docs = ["Q: q\nSQL: SELECT 1"]
    prompt = _build_prompt(_contract_state(), docs, output_contract=True)
    assert prompt.count(OUTPUT_CONTRACT) == 1
    assert prompt.index(OUTPUT_CONTRACT) < prompt.index("Question: which vendors are in Taiwan?")


def test_output_contract_text_is_leakage_disciplined():
    """M3c spec §4: generic conventions only -- the block may not name any
    schema table (single source of truth: the enrichment YAML catalog)."""
    from agent.nodes.generate_sql import OUTPUT_CONTRACT
    from index.schema_cards import load_table_catalog

    lowered = OUTPUT_CONTRACT.lower()
    for table in load_table_catalog():
        assert table.lower() not in lowered


def test_generate_sql_threads_the_contract_flag_through(make_fake_llm):
    from agent.nodes.generate_sql import OUTPUT_CONTRACT

    fake_llm = make_fake_llm(SqlDraft(sql="SELECT vendor_name FROM vendors LIMIT 5"))
    fake_collection = MagicMock()
    fake_collection.query.return_value = {
        "metadatas": [[{"input": "q", "output": "SELECT 1"}]]
    }

    generate_sql(_contract_state(), llm=fake_llm, few_shot_collection=fake_collection, output_contract=True)
    assert OUTPUT_CONTRACT in fake_llm.calls[0]

    fake_llm2 = make_fake_llm(SqlDraft(sql="SELECT 1"))
    generate_sql(_contract_state(), llm=fake_llm2, few_shot_collection=fake_collection)
    assert OUTPUT_CONTRACT not in fake_llm2.calls[0]
