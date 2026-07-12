"""Mandatory grounding node: dense-retrieve the top-k schema cards
relevant to the question (spec §13.2/§13.7). Deterministic retrieval --
no Gemini call, so no test here ever needs a fake LLM.
"""

from __future__ import annotations

from agent.config import SEARCH_SCHEMA_TOP_K
from agent.state import AgentState
from index.chroma_client import get_chroma_client, get_embedding_function
from index.schema_cards import load_schema_cards


def search_schema(
    state: AgentState,
    *,
    collection=None,
    top_k: int = SEARCH_SCHEMA_TOP_K,
    collection_name: str = "schema_cards",
) -> dict:
    if collection is None:
        collection = get_chroma_client().get_collection(
            collection_name, embedding_function=get_embedding_function()
        )
    results = collection.query(query_texts=[state["question"]], n_results=top_k)
    cards = list(results["metadatas"][0])
    return {"schema_cards": cards}


def full_schema_cards(state: AgentState) -> dict:
    """Experiment-1 candidate node (M3b spec §5.2): bypass dense retrieval
    entirely and inject ALL enriched schema cards into state -- at 8
    tables the whole catalog fits in-context, and this variant measures
    whether top-k retrieval earns its place at this scale. Same
    {"table", "card_text"} shape the retrieval path produces.
    Deterministic: no Chroma query, no Gemini call."""
    return {"schema_cards": load_schema_cards()}
