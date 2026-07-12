"""One-off build script: embeds every few-shot NL/SQL example into the
``few_shot_examples`` Chroma collection, so ``generate_sql`` can
dense-retrieve the top-``FEW_SHOT_TOP_K`` examples instead of always using
the same fixed slice. Run via
``.venv/bin/python -m index.build_few_shot_index``.
"""

from __future__ import annotations

from index.chroma_client import get_chroma_client, get_embedding_function
from index.few_shot import load_few_shot


def build_few_shot_index(persist_dir: str = "index/chroma_db") -> None:
    client = get_chroma_client(persist_dir)
    collection = client.get_or_create_collection(
        "few_shot_examples", embedding_function=get_embedding_function()
    )
    examples = load_few_shot()
    collection.upsert(
        ids=[str(i) for i in range(len(examples))],
        documents=[ex["input"] for ex in examples],
        metadatas=[{"input": ex["input"], "output": ex["output"]} for ex in examples],
    )


if __name__ == "__main__":
    build_few_shot_index()
    print("few_shot_examples index built.")
