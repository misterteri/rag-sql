"""Golden-set validation gate (M3a spec §3). Every constraint here is a
hard authoring requirement -- if a constraint must change, change the M3a
spec first."""

import json
import re

import pytest

from eval.exec_accuracy import tables_in_sql
from guard.parser import guard_sql
from guard.sandbox import open_ro
from index.schema_cards import load_table_catalog

GOLDEN_PATH = "eval/golden.jsonl"
ALL_TABLES = {
    "vendors", "items", "alternate_parts", "price_quotations",
    "purchase_orders", "po_lines", "receipt_history", "demand_forecast",
}
DIFFICULTIES = {"easy", "medium", "hard"}
CATEGORIES = {
    "vendors", "items_parts", "pricing", "alternate_parts",
    "po_lifecycle", "receipts", "forecast", "cross_domain", "value_grounding",
}
# CJK unified ideographs + kana + hangul -- matches the generator's stems.
_CJK = re.compile(r"[぀-ヿ一-鿿가-힯]")


@pytest.fixture(scope="module")
def golden() -> list[dict]:
    with open(GOLDEN_PATH, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_every_row_has_exactly_the_six_fields(golden):
    for row in golden:
        assert set(row) == {
            "id", "question", "gold_sql", "gold_tables", "difficulty", "category",
        }, row.get("id")


def test_ids_unique_and_zero_padded(golden):
    ids = [r["id"] for r in golden]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"g\d{3}", i) for i in ids)


def test_vocabularies(golden):
    for row in golden:
        assert row["difficulty"] in DIFFICULTIES, row["id"]
        assert row["category"] in CATEGORIES, row["id"]
        assert isinstance(row["gold_tables"], list) and row["gold_tables"], row["id"]


def test_base_stratification_is_exactly_30_45_25(golden):
    base = [r for r in golden if r["category"] != "value_grounding"]
    assert len(base) == 100
    counts = {d: sum(r["difficulty"] == d for r in base) for d in DIFFICULTIES}
    assert counts == {"easy": 30, "medium": 45, "hard": 25}


def test_value_grounding_slice_has_at_least_10_rows(golden):
    assert sum(r["category"] == "value_grounding" for r in golden) >= 10


def test_every_table_is_covered(golden):
    covered = set().union(*(set(r["gold_tables"]) for r in golden))
    assert covered == ALL_TABLES


def test_at_least_15_alternate_parts_joins(golden):
    joins = [r for r in golden if "alternate_parts" in tables_in_sql(r["gold_sql"])]
    assert len(joins) >= 15


def test_at_least_5_cjk_vendor_questions(golden):
    assert sum(bool(_CJK.search(r["question"])) for r in golden) >= 5


def test_questions_are_english_sentences(golden):
    # English-language questions (master spec reviewer decision #12): CJK is
    # allowed only as embedded vendor-name literals, so require a leading
    # ASCII word in every question.
    for row in golden:
        assert re.match(r"[A-Za-z]", row["question"]), row["id"]


def test_gold_tables_exactly_match_gold_sql(golden):
    for row in golden:
        assert sorted(tables_in_sql(row["gold_sql"])) == sorted(row["gold_tables"]), row["id"]


def test_every_gold_sql_passes_the_guard(golden):
    catalog = load_table_catalog()
    for row in golden:
        verdict = guard_sql(row["gold_sql"], catalog=catalog)
        assert verdict.allowed, f"{row['id']}: {verdict.reason}"


def test_every_gold_sql_returns_1_to_500_rows(golden, db_path):
    # Trusted committed SQL on the read-only handle; no per-call deadline is
    # armed here (that's execute_guarded's job for model SQL), so one shared
    # connection across all rows is safe.
    con = open_ro(db_path)
    try:
        for row in golden:
            rows = con.execute(row["gold_sql"]).fetchall()
            assert 1 <= len(rows) <= 500, f"{row['id']} returned {len(rows)} rows"
    finally:
        con.close()
