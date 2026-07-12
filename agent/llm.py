"""Injectable structured-output LLM client.

Wraps google-genai directly (not a LangChain client) per spec §6's "thin
provider wrapper... one place to swap providers." Every Gemini-calling
node in agent/nodes/ takes an ``llm: StructuredLLM | None`` parameter and
falls back to ``get_structured_client`` only when the caller passes
``None`` -- tests always pass a ``FakeStructuredLLM`` (see
``tests/agent/conftest.py``) instead, so no node's test suite makes a
real network call.

M3a additions (M3a spec §4.2/§6.2 -- master spec §13.5 point 5):
- a fixed throttle sleep (60/GEMINI_RATE_LIMIT_RPM s) before every real
  call, all tiers shared, plus a bounded backoff on quota/429-shaped and
  503/overloaded-shaped errors (at most 10 attempts per call -- see
  ``_RETRY_BACKOFF_S``);
- ``last_usage`` / ``last_throttle_s`` telemetry attributes, set as side
  effects of ``invoke()`` so the ``StructuredLLM`` Protocol's signature
  never changes;
- ``llm_call_entry``, the one shared builder for AgentState.llm_calls
  entries.

Retry-scope note (added after live-trial flakiness on 2026-07-11 surfaced
transient 503s that used to propagate as hard failures on the first
attempt): 429 (quota) and 503 (overloaded/unavailable) are the only
retried shapes. A 404 ("model no longer available") is deliberately NOT
retried here -- it usually means a model was genuinely renamed/retired,
and retrying that 9 times just delays a failure that was never going to
resolve. (The 404s seen during the live trial did resolve on a later,
separate run -- but that is much more likely explained by the same
backend flakiness that also produced the 503s than by 404 itself being
transient; treating 404 as retryable would make a real deprecation hang
for the full backoff schedule before surfacing.)
"""

from __future__ import annotations

import time
from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from agent.config import GEMINI_RATE_LIMIT_RPM, MODEL_TIERS

T = TypeVar("T", bound=BaseModel)

# Module-level seam so tests can no-op/record the throttle+backoff sleeps.
_sleep = time.sleep

# Backoff sleeps before transient-error retries 1..9: one initial attempt
# plus up to nine retries = at most ten attempts per call. After the ninth
# retry fails, the error propagates (run_eval records it as a failure
# row). The first three tiers grow (5/10/20s); the rest plateau at 30s --
# by attempt 5 or 6 a real quota window has long since reset, so growing
# further just adds wall-clock time without improving the odds.
_RETRY_BACKOFF_S = (5.0, 10.0, 20.0, 30.0, 30.0, 30.0, 30.0, 30.0, 30.0)


class StructuredOutputError(Exception):
    """Raised when Gemini's structured-output parse failed (e.g. a safety
    block or schema mismatch) -- response.parsed was None rather than a
    validated instance of the requested schema.
    """


def _is_transient_error(e: Exception) -> bool:
    """Duck-typed detection of errors worth retrying: 429/quota and
    503/overloaded-or-unavailable. google-genai's ClientError/ServerError
    carries ``code``; string matching covers wrapped/re-raised shapes.
    Deliberately not importing google.genai.errors at module level (the
    SDK stays a lazy import inside invoke).

    404 ("model no longer available") is deliberately excluded -- see the
    module docstring's retry-scope note.
    """
    code = getattr(e, "code", None)
    text = str(e)
    return (
        code == 429
        or "RESOURCE_EXHAUSTED" in text
        or "429" in text
        or code == 503
        or "UNAVAILABLE" in text
        or "503" in text
    )


@runtime_checkable
class StructuredLLM(Protocol):
    def invoke(self, prompt: str) -> BaseModel: ...


def llm_call_entry(node: str, llm: object, latency_s: float) -> dict:
    """One AgentState.llm_calls entry. ``model`` is the MODEL_TIERS config
    literal (never read off the client). Telemetry attributes are read
    defensively: nothing in the StructuredLLM Protocol guarantees they
    exist (fakes may omit them), so tokens may be None."""
    usage = getattr(llm, "last_usage", None) or {}
    return {
        "node": node,
        "model": MODEL_TIERS[node],
        "prompt_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "latency_s": latency_s,
        "throttle_s": getattr(llm, "last_throttle_s", 0.0),
    }


class GeminiStructuredClient:
    """Real client: Gemini's native structured output (response_schema),
    not a LangChain wrapper. Thinking budget 0 by default per spec §6/§9;
    M4 exp 8 (M4 spec §6.2) threads an optional constructor budget — never
    an invoke() parameter, so the StructuredLLM Protocol stays frozen.

    Requires google-genai>=2.0 (requirements.txt) -- ``ThinkingConfig``
    only gained a ``thinking_budget`` field at 2.0; older 0.x/1.x releases
    only expose ``include_thoughts`` and raise a pydantic ValidationError
    on ``ThinkingConfig(thinking_budget=0)``.
    """

    def __init__(self, schema: type[BaseModel], *, model: str, thinking_budget: int = 0):
        self._schema = schema
        self._model = model
        self._thinking_budget = thinking_budget
        self.last_usage: dict | None = None
        self.last_throttle_s: float = 0.0

    def invoke(self, prompt: str) -> BaseModel:
        from google import genai
        from google.genai import types

        client = genai.Client()
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=self._schema,
            thinking_config=types.ThinkingConfig(thinking_budget=self._thinking_budget),
        )

        self.last_throttle_s = 0.0
        response = None
        for attempt in range(1 + len(_RETRY_BACKOFF_S)):
            if attempt:
                backoff = _RETRY_BACKOFF_S[attempt - 1]
                _sleep(backoff)
                self.last_throttle_s += backoff
            throttle = 60.0 / GEMINI_RATE_LIMIT_RPM
            _sleep(throttle)
            self.last_throttle_s += throttle
            try:
                response = client.models.generate_content(
                    model=self._model, contents=prompt, config=config
                )
                break
            except Exception as e:
                if attempt == len(_RETRY_BACKOFF_S) or not _is_transient_error(e):
                    raise

        if response.parsed is None:
            feedback = getattr(response, "prompt_feedback", None)
            if feedback is not None:
                detail = f"prompt_feedback={feedback!r}"
            else:
                detail = "no prompt_feedback available"
            raise StructuredOutputError(
                f"Gemini structured-output parse failed for schema "
                f"{self._schema.__name__!r} ({detail})"
            )

        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            self.last_usage = None
        else:
            self.last_usage = {
                "prompt_tokens": usage.prompt_token_count,
                "output_tokens": usage.candidates_token_count,
                "total_tokens": usage.total_token_count,
            }
        return response.parsed


def get_structured_client(
    schema: type[T], *, model: str, thinking_budget: int = 0
) -> StructuredLLM:
    return GeminiStructuredClient(schema, model=model, thinking_budget=thinking_budget)
