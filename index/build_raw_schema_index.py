"""One-off build script: embeds every RAW schema card into the
``schema_cards_raw`` Chroma collection (M3b spec §5.4) -- the candidate
index for the enriched-vs-raw experiment. The enriched ``schema_cards``
collection and its build script are untouched. Run via
``.venv/bin/python -m index.build_raw_schema_index``.
"""

from __future__ import annotations

from index.chroma_client import get_chroma_client, get_embedding_function
from index.raw_schema_cards import load_raw_schema_cards


def build_raw_schema_index(
    db_path: str = "data/db.sqlite", persist_dir: str = "index/chroma_db"
) -> None:
    client = get_chroma_client(persist_dir)
    collection = client.get_or_create_collection(
        "schema_cards_raw", embedding_function=get_embedding_function()
    )
    cards = load_raw_schema_cards(db_path)
    collection.upsert(
        ids=[c["table"] for c in cards],
        documents=[c["card_text"] for c in cards],
        metadatas=[{"table": c["table"], "card_text": c["card_text"]} for c in cards],
    )


if __name__ == "__main__":
    build_raw_schema_index()
    print("schema_cards_raw index built.")
