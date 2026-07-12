from pipeline.contracts import GuardrailVerdict, StageEvent


def test_guardrail_verdict_fields():
    v = GuardrailVerdict(allowed=False, category="stacked", rendered_sql=None, reason="two statements")
    assert v.allowed is False
    assert v.category == "stacked"
    assert v.rendered_sql is None
    assert v.reason == "two statements"


def test_verdict_is_frozen():
    v = GuardrailVerdict(allowed=True, category="ok", rendered_sql="SELECT 1 LIMIT 500", reason="")
    try:
        v.allowed = False
    except Exception:
        return
    raise AssertionError("GuardrailVerdict should be immutable")


def test_stage_event_fields():
    e = StageEvent(stage="guard", status="pass", payload={"rendered_sql": "SELECT 1"})
    assert e.stage == "guard" and e.status == "pass"
    assert e.payload["rendered_sql"] == "SELECT 1"
