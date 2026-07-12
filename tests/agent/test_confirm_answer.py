"""Proves confirm_answer's pause/resume pattern in isolation, on a
minimal 2-node graph, before Task 4 wires it into the full agent graph
(design doc 2026-07-09-hitl-redo-loop-design.md §2.2) -- same pattern
tests/agent/test_clarify_interrupt.py established for clarify.
"""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from agent.nodes.confirm_answer import confirm_answer
from agent.state import AgentState


def _build_test_graph():
    builder = StateGraph(AgentState)
    builder.add_node("confirm_answer", confirm_answer)
    builder.add_edge(START, "confirm_answer")
    builder.add_edge("confirm_answer", END)
    return builder.compile(checkpointer=InMemorySaver())


def test_confirm_answer_interrupts_with_question_sql_rows_then_resumes_ok():
    graph = _build_test_graph()
    config = {"configurable": {"thread_id": "confirm-ok"}}

    paused = graph.invoke(
        {"question": "which vendors are in Taiwan?", "sql": "SELECT 1", "rows": [(1,)]},
        config,
    )
    assert "__interrupt__" in paused
    payload = paused["__interrupt__"][0].value
    assert payload == {
        "question": "which vendors are in Taiwan?",
        "sql": "SELECT 1",
        "rows": [(1,)],
    }

    resumed = graph.invoke(Command(resume="ok"), config)
    assert resumed["redo_verdict"] == "ok"
    assert "__interrupt__" not in resumed


def test_confirm_answer_resumes_with_wrong_verdict():
    graph = _build_test_graph()
    config = {"configurable": {"thread_id": "confirm-wrong"}}
    graph.invoke({"question": "q", "sql": "SELECT 1", "rows": []}, config)

    resumed = graph.invoke(Command(resume="wrong"), config)
    assert resumed["redo_verdict"] == "wrong"
