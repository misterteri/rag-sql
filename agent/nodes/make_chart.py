"""Question + a sample of the result rows -> a structured chart config
(spec §4/§6's S6, unchanged in spirit). Only the first 20 rows are shown
to the model -- this node proposes a chart shape, it doesn't render one.
"""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, Field

from agent.config import MODEL_TIERS
from agent.llm import StructuredLLM, get_structured_client, llm_call_entry
from agent.state import AgentState

_ROW_SAMPLE = 20


class ChartConfig(BaseModel):
    chart_type: Literal["bar", "line", "table"] = Field(description="Best chart shape for these rows.")
    x: str = Field(description="Column name for the x-axis / category.")
    y: str = Field(description="Column name for the y-axis / value.")
    title: str = Field(description="Short chart title.")


def make_chart(state: AgentState, *, llm: StructuredLLM | None = None) -> dict:
    llm = llm or get_structured_client(ChartConfig, model=MODEL_TIERS["make_chart"])
    sample = state["rows"][:_ROW_SAMPLE]
    prompt = f"Question: {state['question']}\nResult rows (sample): {sample}\nPropose a chart config."
    start = time.monotonic()
    config = llm.invoke(prompt)
    latency_s = time.monotonic() - start
    return {
        "chart_config": config.model_dump(),
        "llm_calls": [llm_call_entry("make_chart", llm, latency_s)],
    }
