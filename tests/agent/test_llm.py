from pydantic import BaseModel

from agent.llm import (
    GeminiStructuredClient,
    StructuredLLM,
    StructuredOutputError,
    get_structured_client,
)


class _Echo(BaseModel):
    text: str


def test_fake_llm_returns_scripted_response(make_fake_llm):
    fake = make_fake_llm(_Echo(text="hello"))
    result = fake.invoke("any prompt")
    assert result == _Echo(text="hello")
    assert fake.calls == ["any prompt"]


def test_fake_llm_cycles_through_a_list_of_responses(make_fake_llm):
    fake = make_fake_llm([_Echo(text="first"), _Echo(text="second")])
    assert fake.invoke("p1") == _Echo(text="first")
    assert fake.invoke("p2") == _Echo(text="second")


def test_get_structured_client_returns_something_invokable():
    client = get_structured_client(_Echo, model="gemini-2.5-flash-lite")
    assert isinstance(client, StructuredLLM)


class _FakeResponse:
    """Stand-in for google.genai's response object when structured-output
    parsing fails (safety block / schema mismatch) -- parsed is None."""

    def __init__(self, prompt_feedback=None):
        self.parsed = None
        self.prompt_feedback = prompt_feedback


class _FakeModels:
    def __init__(self, response):
        self._response = response

    def generate_content(self, **kwargs):
        return self._response


class _FakeGenaiClient:
    def __init__(self, response):
        self.models = _FakeModels(response)


def test_invoke_raises_structured_output_error_when_parsed_is_none(monkeypatch):
    """Guards against google-genai returning parsed=None on a safety block
    or malformed structured parse, instead of silently passing None to the
    caller (which would raise an opaque AttributeError deep in a node)."""
    import agent.llm as agent_llm
    import google.genai as genai_module
    import google.genai.types as types_module

    monkeypatch.setattr(agent_llm, "_sleep", lambda s: None)
    fake_response = _FakeResponse(prompt_feedback="BLOCK_REASON_SAFETY")
    monkeypatch.setattr(
        genai_module, "Client", lambda: _FakeGenaiClient(fake_response)
    )
    # Stub the config/thinking-config constructors too: the installed
    # google-genai version in this env doesn't matter here since we never
    # send these objects anywhere real -- only client.models.generate_content
    # (faked above) sees them, so a plain dict stand-in is enough to keep
    # this test scoped to GeminiStructuredClient.invoke's own guard logic.
    monkeypatch.setattr(types_module, "GenerateContentConfig", lambda **kw: kw)
    monkeypatch.setattr(types_module, "ThinkingConfig", lambda **kw: kw)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash-lite")

    try:
        client.invoke("any prompt")
        raise AssertionError("expected StructuredOutputError")
    except StructuredOutputError as exc:
        assert "Echo" in str(exc)
        assert "BLOCK_REASON_SAFETY" in str(exc)


from types import SimpleNamespace

import agent.llm as agent_llm
from agent.llm import _is_transient_error, llm_call_entry


class _FakeUsage:
    prompt_token_count = 210
    candidates_token_count = 24
    total_token_count = 234


class _FakeOkResponse:
    def __init__(self, usage=_FakeUsage()):
        self.parsed = _Echo(text="ok")
        self.usage_metadata = usage


class _FlakyModels:
    """Raises ``error`` for the first ``failures`` calls, then succeeds."""

    def __init__(self, response, *, failures=0, error=None):
        self._response = response
        self._failures = failures
        self._error = error
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        if self.calls <= self._failures:
            raise self._error
        return self._response


class _QuotaError(Exception):
    code = 429


class _UnavailableError(Exception):
    code = 503


class _NotFoundError(Exception):
    code = 404


class _BoringError(Exception):
    pass


def _patch_genai(monkeypatch, models):
    import google.genai as genai_module
    import google.genai.types as types_module

    fake_client = SimpleNamespace(models=models)
    monkeypatch.setattr(genai_module, "Client", lambda: fake_client)
    monkeypatch.setattr(types_module, "GenerateContentConfig", lambda **kw: kw)
    monkeypatch.setattr(types_module, "ThinkingConfig", lambda **kw: kw)
    return models


def _patch_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(agent_llm, "_sleep", slept.append)
    return slept


def test_invoke_sleeps_the_fixed_throttle_before_the_call(monkeypatch):
    _patch_genai(monkeypatch, _FlakyModels(_FakeOkResponse()))
    slept = _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    client.invoke("any prompt")

    assert slept == [60.0 / 100]  # GEMINI_RATE_LIMIT_RPM = 100 -> 0.6s fixed sleep
    assert client.last_throttle_s == 60.0 / 100


def test_invoke_records_last_usage_from_usage_metadata(monkeypatch):
    _patch_genai(monkeypatch, _FlakyModels(_FakeOkResponse()))
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    client.invoke("any prompt")

    assert client.last_usage == {
        "prompt_tokens": 210,
        "output_tokens": 24,
        "total_tokens": 234,
    }


def test_invoke_sets_last_usage_none_when_metadata_missing(monkeypatch):
    _patch_genai(monkeypatch, _FlakyModels(_FakeOkResponse(usage=None)))
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    client.invoke("any prompt")

    assert client.last_usage is None


def test_invoke_retries_quota_errors_with_backoff_then_succeeds(monkeypatch):
    models = _patch_genai(
        monkeypatch,
        _FlakyModels(_FakeOkResponse(), failures=2, error=_QuotaError("quota")),
    )
    slept = _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    result = client.invoke("any prompt")

    assert result == _Echo(text="ok")
    assert models.calls == 3
    # attempt 0: throttle; retry 1: backoff 5 + throttle; retry 2: backoff 10 + throttle
    assert slept == [0.6, 5.0, 0.6, 10.0, 0.6]
    assert client.last_throttle_s == sum(slept)


def test_invoke_gives_up_after_nine_retries(monkeypatch):
    models = _patch_genai(
        monkeypatch,
        _FlakyModels(_FakeOkResponse(), failures=99, error=_QuotaError("quota")),
    )
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    try:
        client.invoke("any prompt")
        raise AssertionError("expected _QuotaError")
    except _QuotaError:
        pass
    assert models.calls == 10  # 1 initial + 9 retries


def test_invoke_retries_503_errors_too(monkeypatch):
    """503/UNAVAILABLE used to propagate as a hard failure on the first
    attempt -- real Gemini backend flakiness observed 2026-07-11 showed
    this is exactly as worth retrying as a 429."""
    models = _patch_genai(
        monkeypatch,
        _FlakyModels(_FakeOkResponse(), failures=2, error=_UnavailableError("busy")),
    )
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    result = client.invoke("any prompt")

    assert result == _Echo(text="ok")
    assert models.calls == 3


def test_invoke_does_not_retry_404_errors(monkeypatch):
    """404 ("model no longer available") is deliberately excluded from the
    retry set -- see agent/llm.py's module docstring retry-scope note."""
    models = _patch_genai(
        monkeypatch,
        _FlakyModels(_FakeOkResponse(), failures=99, error=_NotFoundError("gone")),
    )
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    try:
        client.invoke("any prompt")
        raise AssertionError("expected _NotFoundError")
    except _NotFoundError:
        pass
    assert models.calls == 1


def test_invoke_does_not_retry_non_transient_errors(monkeypatch):
    models = _patch_genai(
        monkeypatch,
        _FlakyModels(_FakeOkResponse(), failures=99, error=_BoringError("boom")),
    )
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    try:
        client.invoke("any prompt")
        raise AssertionError("expected _BoringError")
    except _BoringError:
        pass
    assert models.calls == 1


def test_is_transient_error_shapes():
    assert _is_transient_error(_QuotaError("x"))
    assert _is_transient_error(Exception("429 RESOURCE_EXHAUSTED: quota"))
    assert _is_transient_error(Exception("RESOURCE_EXHAUSTED"))
    assert _is_transient_error(_UnavailableError("x"))
    assert _is_transient_error(Exception("503 UNAVAILABLE: model is overloaded"))
    assert not _is_transient_error(Exception("connection reset"))
    assert not _is_transient_error(_NotFoundError("gone"))
    assert not _is_transient_error(Exception("404 NOT_FOUND: model no longer available"))


def test_llm_call_entry_with_plain_fake_defaults(make_fake_llm):
    from agent.nodes.scope_gate import ScopeFeedback

    fake = make_fake_llm(ScopeFeedback(grade="in_scope", reasoning="r"))
    entry = llm_call_entry("scope_gate", fake, 1.25)
    assert entry == {
        "node": "scope_gate",
        "model": "gemini-2.5-flash-lite",
        "prompt_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "latency_s": 1.25,
        "throttle_s": 0.0,
    }


def test_llm_call_entry_reads_usage_and_throttle(make_fake_llm):
    from agent.nodes.generate_sql import SqlDraft

    fake = make_fake_llm(SqlDraft(sql="SELECT 1"))
    fake.last_usage = {"prompt_tokens": 9, "output_tokens": 2, "total_tokens": 11}
    fake.last_throttle_s = 7.5
    entry = llm_call_entry("generate_sql", fake, 8.5)
    assert entry["model"] == "gemini-2.5-flash"
    assert entry["prompt_tokens"] == 9
    assert entry["output_tokens"] == 2
    assert entry["total_tokens"] == 11
    assert entry["latency_s"] == 8.5
    assert entry["throttle_s"] == 7.5


class _CapturingModels:
    def __init__(self, response):
        self._response = response
        self.kwargs = None

    def generate_content(self, **kwargs):
        self.kwargs = kwargs
        return self._response


def test_thinking_budget_defaults_to_zero(monkeypatch):
    """M4 spec §6.2 baseline invariance: an unconfigured client sends
    thinking_budget=0, exactly today's hardcoded behavior."""
    models = _CapturingModels(_FakeOkResponse())
    _patch_genai(monkeypatch, models)
    _patch_sleep(monkeypatch)

    client = GeminiStructuredClient(_Echo, model="gemini-2.5-flash")
    client.invoke("any prompt")

    assert models.kwargs["config"]["thinking_config"] == {"thinking_budget": 0}


def test_thinking_budget_parameter_reaches_thinking_config(monkeypatch):
    models = _CapturingModels(_FakeOkResponse())
    _patch_genai(monkeypatch, models)
    _patch_sleep(monkeypatch)

    client = get_structured_client(_Echo, model="gemini-2.5-flash", thinking_budget=512)
    client.invoke("any prompt")

    assert models.kwargs["config"]["thinking_config"] == {"thinking_budget": 512}
