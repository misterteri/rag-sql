"""One-off build script: embeds the distinct values of every low-cardinality
categorical column into the ``column_values`` Chroma collection -- the
pre-built value-linking index spec §13.7 chose over a live ``SELECT
DISTINCT`` per request.

Not a guardrail-invariant concern: this runs a small, hardcoded list of
``SELECT DISTINCT <col> FROM <table>`` queries -- table/column names come
from ``CATEGORICAL_COLUMNS`` below, never from user or model input -- the
same build-time-only relationship ``data/generate_db.py`` itself has to
the DB. Run via ``.venv/bin/python -m index.build_value_index``.
"""

from __future__ import annotations

import sqlite3

from index.chroma_client import get_chroma_client, get_embedding_function

CATEGORICAL_COLUMNS: list[tuple[str, str]] = [
    ("vendors", "country"),
    ("vendors", "currency"),
    ("items", "category"),
    ("items", "uom"),
    ("purchase_orders", "status"),
]


def build_value_index(db_path: str = "data/db.sqlite", persist_dir: str = "index/chroma_db") -> None:
    client = get_chroma_client(persist_dir)
    collection = client.get_or_create_collection(
        "column_values", embedding_function=get_embedding_function()
    )

    con = sqlite3.connect(db_path)
    try:
        ids, documents, metadatas = [], [], []
        for table, column in CATEGORICAL_COLUMNS:
            rows = con.execute(f"SELECT DISTINCT {column} FROM {table}").fetchall()
            for (value,) in rows:
                ids.append(f"{table}.{column}={value}")
                # Include column context to improve semantic matching for queries about specific fields
                documents.append(f"{column} {value}")
                metadatas.append({"table": table, "column": column, "value": str(value)})
        collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
    finally:
        con.close()


if __name__ == "__main__":
    build_value_index()
    print("column_values index built.")
