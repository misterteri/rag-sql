"""No-LLM pre-deploy proof (rag-epub's wiring_check.py pattern, adapted --
design doc 2026-07-11-hf-space-deployment-design.md §8 step 2). Run from
the assembled staging tree; exit 0 = safe to upload. Proves: the committed
DB opens read-only and executes a guarded query WITH real column names;
dense retrieval answers with real card text; the baseline graph builds
(the runtime import closure is complete). No Gemini call, no API key.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_space_index import ensure_index


def main() -> int:
    built = ensure_index()
    print(f"index: built {built or 'nothing (already populated)'}")

    from guard.parser import guard_sql
    from guard.sandbox import execute_guarded, open_ro

    verdict = guard_sql("SELECT vendor_name, country FROM vendors LIMIT 3")
    assert verdict.allowed, verdict.reason
    con = open_ro("data/db.sqlite")
    try:
        rows, columns = execute_guarded(con, verdict.rendered_sql, with_columns=True)
    finally:
        con.close()
    assert len(rows) == 3, f"expected 3 rows, got {len(rows)}"
    assert columns == ["vendor_name", "country"], f"bad headers: {columns}"

    from index.chroma_client import get_chroma_client, get_embedding_function

    col = get_chroma_client().get_collection(
        "schema_cards", embedding_function=get_embedding_function()
    )
    cards = col.query(query_texts=["which vendors quote in USD?"], n_results=3)["metadatas"][0]
    assert len(cards) == 3 and all(c.get("card_text") for c in cards), "retrieval returned no card text"

    from agent.graph import build_graph

    build_graph()  # DEFAULT_TOGGLES -- proves the import closure is complete

    print("WIRING OK: db + guard + columns + retrieval + graph build")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
