from __future__ import annotations

import pytest
from pydantic import BaseModel


class FakeStructuredLLM:
    """Test double for agent.llm.StructuredLLM. Returns a pre-scripted
    Pydantic instance (or the next one off a list) instead of calling
    Gemini -- every node test in this plan uses this, never a real client.
    """

    def __init__(self, responses: BaseModel | list[BaseModel]):
        self._responses = responses if isinstance(responses, list) else [responses]
        self._calls: list[str] = []

    def invoke(self, prompt: str) -> BaseModel:
        self._calls.append(prompt)
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]

    @property
    def calls(self) -> list[str]:
        return self._calls


@pytest.fixture
def make_fake_llm():
    return FakeStructuredLLM
