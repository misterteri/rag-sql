"""Proves the checkpointer-backed pause/resume pattern (spec §13.7) works
in isolation, on a minimal 2-node graph, before Task 8 wires clarify/
scope_gate into the full agent graph.
"""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from agent.nodes.clarify import clarify
from agent.nodes.scope_gate import ScopeFeedback, scope_gate
from agent.state import AgentState


def _route(state):
    return END if state["is_in_scope"] else "clarify"


def _build_test_graph(llm):
    builder = StateGraph(AgentState)
    builder.add_node("scope_gate", lambda state: scope_gate(state, llm=llm))
    builder.add_node("clarify", clarify)
    builder.add_edge(START, "scope_gate")
    builder.add_conditional_edges("scope_gate", _route, {END: END, "clarify": "clarify"})
    builder.add_edge("clarify", "scope_gate")
    return builder.compile(checkpointer=InMemorySaver())


def test_out_of_scope_question_pauses_then_resumes_to_acceptance(make_fake_llm):
    fake = make_fake_llm(
        [
            ScopeFeedback(grade="out_of_scope", reasoning="not procurement"),
            ScopeFeedback(grade="in_scope", reasoning="about vendors"),
        ]
    )
    graph = _build_test_graph(fake)
    config = {"configurable": {"thread_id": "test-thread"}}

    result = graph.invoke({"question": "what's the weather?"}, config)
    assert "__interrupt__" in result
    assert graph.get_state(config).next == ("clarify",)

    resumed = graph.invoke(Command(resume="which vendors are in Taiwan?"), config)
    assert resumed["is_in_scope"] is True
    assert "__interrupt__" not in resumed
