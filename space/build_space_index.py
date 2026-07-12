"""Startup Chroma rebuild for the Space (design doc
2026-07-11-hf-space-deployment-design.md §4.3). The Space commits NO Chroma
binary -- the persist dir is version-fragile and opaque to the release
script's scrub gates -- so the 3 baseline collections are rebuilt from the
tracked YAML sources + committed db.sqlite at startup: 8 schema cards + 18
few-shot examples + ~80 categorical values through bge-small, seconds on
the free CPU tier (the embedder loads at startup anyway for query-time
retrieval). schema_cards_raw is experiment-3-only and never built here.
Idempotent: a warm restart skips any collection that already has documents.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from index.build_few_shot_index import build_few_shot_index
from index.build_schema_index import build_schema_index
from index.build_value_index import build_value_index
from index.chroma_client import get_chroma_client

BASELINE_COLLECTIONS = ("schema_cards", "few_shot_examples", "column_values")

_BUILDERS = {
    "schema_cards": build_schema_index,
    "few_shot_examples": build_few_shot_index,
    "column_values": build_value_index,
}


def ensure_index(persist_dir: str = "index/chroma_db", *, client=None) -> list[str]:
    """Build every baseline collection that is missing or empty; return the
    names built (in BASELINE_COLLECTIONS order). ``client`` is a test seam."""
    client = client or get_chroma_client(persist_dir)
    built = []
    for name in BASELINE_COLLECTIONS:
        try:
            if client.get_collection(name).count() > 0:
                continue
        except Exception:
            pass  # missing collection -> build it
        _BUILDERS[name](persist_dir=persist_dir)
        built.append(name)
    return built


if __name__ == "__main__":
    print(f"built: {ensure_index() or 'nothing (all collections populated)'}")
