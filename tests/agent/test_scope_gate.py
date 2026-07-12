from agent.nodes.scope_gate import ScopeFeedback, scope_gate


def test_scope_gate_marks_in_scope_question(make_fake_llm):
    fake = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))

    result = scope_gate({"question": "which vendors are in Taiwan?"}, llm=fake)

    assert result["is_in_scope"] is True
    assert result["scope_reasoning"] == "about vendors"
    (entry,) = result["llm_calls"]
    assert entry["node"] == "scope_gate"
    assert entry["model"] == "gemini-2.5-flash-lite"
    assert entry["prompt_tokens"] is None  # plain fake exposes no last_usage
    assert entry["output_tokens"] is None
    assert entry["total_tokens"] is None
    assert entry["latency_s"] >= 0.0
    assert entry["throttle_s"] == 0.0


def test_scope_gate_marks_out_of_scope_question(make_fake_llm):
    fake = make_fake_llm(ScopeFeedback(grade="out_of_scope", reasoning="not about procurement"))

    result = scope_gate({"question": "what's the weather today?"}, llm=fake)

    assert result["is_in_scope"] is False
    assert result["scope_reasoning"] == "not about procurement"


def test_scope_gate_propagates_client_usage_telemetry(make_fake_llm):
    fake = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="about vendors"))
    fake.last_usage = {"prompt_tokens": 210, "output_tokens": 24, "total_tokens": 234}
    fake.last_throttle_s = 7.5

    result = scope_gate({"question": "which vendors are in Taiwan?"}, llm=fake)

    (entry,) = result["llm_calls"]
    assert entry["prompt_tokens"] == 210
    assert entry["output_tokens"] == 24
    assert entry["total_tokens"] == 234
    assert entry["throttle_s"] == 7.5
