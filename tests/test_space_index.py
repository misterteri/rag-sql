"""ensure_index (design doc 2026-07-11-hf-space-deployment-design.md §4.3):
thin composition of the three already-tested index builders, with
skip-if-populated idempotence so a warm Space restart doesn't re-embed.
Builders and client are faked -- the builders' own behavior is covered by
tests/index/*.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "space"))
import build_space_index


class FakeCollection:
    def __init__(self, n):
        self._n = n

    def count(self):
        return self._n


class FakeClient:
    def __init__(self, counts: dict):
        self._counts = counts

    def get_collection(self, name):
        if name not in self._counts:
            raise ValueError(f"no collection {name}")
        return FakeCollection(self._counts[name])


def test_builds_only_missing_or_empty_collections(monkeypatch):
    calls = []
    for name in build_space_index.BASELINE_COLLECTIONS:
        monkeypatch.setitem(
            build_space_index._BUILDERS, name,
            lambda persist_dir, _n=name: calls.append(_n),
        )
    client = FakeClient({"schema_cards": 8, "few_shot_examples": 0})  # column_values missing
    built = build_space_index.ensure_index("unused-dir", client=client)
    assert built == ["few_shot_examples", "column_values"]
    assert calls == ["few_shot_examples", "column_values"]


def test_fully_populated_is_a_noop(monkeypatch):
    for name in build_space_index.BASELINE_COLLECTIONS:
        monkeypatch.setitem(
            build_space_index._BUILDERS, name,
            lambda persist_dir: (_ for _ in ()).throw(AssertionError("must not build")),
        )
    client = FakeClient({n: 5 for n in build_space_index.BASELINE_COLLECTIONS})
    assert build_space_index.ensure_index("unused-dir", client=client) == []


def test_baseline_collections_exclude_raw_cards():
    # schema_cards_raw is experiment-3-only; DEFAULT_TOGGLES never touches it.
    assert build_space_index.BASELINE_COLLECTIONS == (
        "schema_cards", "few_shot_examples", "column_values",
    )
