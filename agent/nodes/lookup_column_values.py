"""Mandatory value-grounding node: dense-retrieve the real stored literals
closest to phrases in the question (spec §13.2/§13.7) -- kills
``status = 'Completed'``-style hallucinations against a real vocabulary of
OPEN/CLOSED/PARTIAL/CANCELLED. Deterministic retrieval, no Gemini call.
"""

from __future__ import annotations

from agent.config import VALUE_LOOKUP_TOP_K
from agent.state import AgentState
from index.chroma_client import get_chroma_client, get_embedding_function


def lookup_column_values(state: AgentState, *, collection=None, top_k: int = VALUE_LOOKUP_TOP_K) -> dict:
    if collection is None:
        collection = get_chroma_client().get_collection(
            "column_values", embedding_function=get_embedding_function()
        )
    results = collection.query(query_texts=[state["question"]], n_results=top_k)
    values = list(results["metadatas"][0])
    return {"grounded_values": values}
