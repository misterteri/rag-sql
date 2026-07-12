"""Proves generate_paraphrases' prompt-construction discipline (leakage,
never the wrong SQL/rows), that it fires its LLM call exactly once even
across a LATER node's pause/resume boundary, and pick_paraphrase's own
pause/resume pattern (design doc 2026-07-09-hitl-redo-loop-design.md
§2.1/§2.3), following the same minimal-compiled-graph pattern
test_clarify_interrupt.py established.
"""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from agent.nodes.redo_question import (
    PARAPHRASE_INSTRUCTIONS,
    ParaphraseSet,
    _build_paraphrase_prompt,
    generate_paraphrases,
    pick_paraphrase,
)
from agent.state import AgentState


def _draft(options=None):
    return ParaphraseSet(
        options=options
        or [
            "Which vendor gives the lowest quote for the alternate part itself?",
            "Which vendor gives the lowest quote for the original item's alternate?",
            "Which vendor has the lowest overall quote among Semiconductor items?",
        ]
    )


def _state(**overrides):
    base = {
        "question": "which vendor gives the lowest quote for the alternate part?",
        "sql": "SELECT 999",  # the wrong answer's SQL -- must never leak into the prompt
        "rows": [(1, "wrongvalue")],  # must never leak into the prompt
        "schema_cards": [
            {
                "table": "vendors",
                "card_text": "Table: vendors...\nJoins to price_quotations on vendor_id",
            }
        ],
        "redo_count": 0,
        "repair_count": 3,  # a fully-exhausted repair budget on the wrong attempt --
                             # pick_paraphrase must reset this to 0 for the fresh attempt
        "paraphrase_options": None,
    }
    base.update(overrides)
    return base


def test_prompt_contains_cards_instructions_and_question():
    prompt = _build_paraphrase_prompt(_state())
    assert "Joins to price_quotations on vendor_id" in prompt
    assert PARAPHRASE_INSTRUCTIONS in prompt
    assert prompt.rstrip().endswith(
        "Question: which vendor gives the lowest quote for the alternate part?"
    )


def test_prompt_never_contains_the_wrong_sql_or_rows():
    prompt = _build_paraphrase_prompt(_state())
    assert "SELECT 999" not in prompt
    assert "wrongvalue" not in prompt


def test_paraphrase_instructions_are_leakage_disciplined():
    """Generic instructions only -- no schema table names (the M3c
    OUTPUT_CONTRACT / M4 PLAN_INSTRUCTIONS precedent)."""
    from index.schema_cards import load_table_catalog

    lowered = PARAPHRASE_INSTRUCTIONS.lower()
    for table in load_table_catalog():
        assert table.lower() not in lowered


def test_generate_paraphrases_returns_exactly_options_and_llm_calls(make_fake_llm):
    fake_llm = make_fake_llm(_draft())

    result = generate_paraphrases(_state(), llm=fake_llm)

    assert result["paraphrase_options"] == _draft().options
    assert set(result) == {"paraphrase_options", "llm_calls"}
    (entry,) = result["llm_calls"]
    assert entry["node"] == "generate_paraphrases"
    assert entry["model"] == "gemini-2.5-flash-lite"


def _build_two_node_graph(gen_llm):
    """Mirrors the REAL graph shape (Task 4): generate_paraphrases has no
    pause of its own; pick_paraphrase is the only node that interrupts.
    This is the shape that proves the split actually avoids the
    double-LLM-call bug a single combined node would have -- generate_paraphrases
    must checkpoint past the LLM call BEFORE pick_paraphrase ever pauses."""
    builder = StateGraph(AgentState)
    builder.add_node("generate_paraphrases", lambda s: generate_paraphrases(s, llm=gen_llm))
    builder.add_node("pick_paraphrase", pick_paraphrase)
    builder.add_edge(START, "generate_paraphrases")
    builder.add_edge("generate_paraphrases", "pick_paraphrase")
    builder.add_edge("pick_paraphrase", END)
    return builder.compile(checkpointer=InMemorySaver())


def test_generate_paraphrases_fires_exactly_once_across_the_later_pause_and_resume(make_fake_llm):
    """The specific correctness property that motivated splitting into two
    nodes (design doc §2.1): a resume on pick_paraphrase must NOT re-run
    generate_paraphrases' LLM call."""
    fake_llm = make_fake_llm(_draft())
    graph = _build_two_node_graph(fake_llm)
    config = {"configurable": {"thread_id": "redo-once"}}

    graph.invoke(_state(), config)  # runs generate_paraphrases, pauses at pick_paraphrase
    assert len(fake_llm.calls) == 1

    graph.invoke(Command(resume="a restated question"), config)
    assert len(fake_llm.calls) == 1  # still 1 -- generate_paraphrases did NOT re-run


def test_pick_paraphrase_interrupts_with_the_stored_options_then_resumes_with_a_pick(make_fake_llm):
    fake_llm = make_fake_llm(_draft())
    graph = _build_two_node_graph(fake_llm)
    config = {"configurable": {"thread_id": "redo-pick"}}

    paused = graph.invoke(_state(), config)
    assert "__interrupt__" in paused
    payload = paused["__interrupt__"][0].value
    assert payload["paraphrases"] == _draft().options
    assert payload["original_question"] == _state()["question"]

    resumed = graph.invoke(Command(resume=payload["paraphrases"][0]), config)
    assert resumed["question"] == payload["paraphrases"][0]
    assert resumed["redo_count"] == 1
    assert resumed["repair_count"] == 0


def test_pick_paraphrase_resumes_with_free_typed_text(make_fake_llm):
    fake_llm = make_fake_llm(_draft())
    graph = _build_two_node_graph(fake_llm)
    config = {"configurable": {"thread_id": "redo-free-text"}}

    graph.invoke(_state(redo_count=1), config)
    resumed = graph.invoke(Command(resume="totally different rewording"), config)

    assert resumed["question"] == "totally different rewording"
    assert resumed["redo_count"] == 2
