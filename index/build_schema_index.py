"""One-off build script: embeds every schema card into the ``schema_cards``
Chroma collection. Run after ``data/generate_db.py`` (or any time
``data/schema_enrichment.yaml`` changes) via
``.venv/bin/python -m index.build_schema_index``.
"""

from __future__ import annotations

from index.chroma_client import get_chroma_client, get_embedding_function
from index.schema_cards import load_schema_cards


def build_schema_index(persist_dir: str = "index/chroma_db") -> None:
    client = get_chroma_client(persist_dir)
    collection = client.get_or_create_collection(
        "schema_cards", embedding_function=get_embedding_function()
    )
    cards = load_schema_cards()
    collection.upsert(
        ids=[c["table"] for c in cards],
        documents=[c["card_text"] for c in cards],
        metadatas=[{"table": c["table"], "card_text": c["card_text"]} for c in cards],
    )


if __name__ == "__main__":
    build_schema_index()
    print("schema_cards index built.")
