from data.generate_db import TABLES
from index.schema_cards import load_enrichment, load_schema_cards, load_table_catalog


def test_every_db_table_has_a_card():
    tables = {c["table"] for c in load_schema_cards()}
    assert set(TABLES) <= tables, f"missing cards for {set(TABLES) - tables}"


def test_catalog_matches_db_tables():
    assert load_table_catalog() == set(TABLES)  # single source of truth, no drift


def test_card_contains_required_sections():
    card = next(c for c in load_schema_cards() if c["table"] == "vendors")
    for section in ("Purpose:", "Columns:", "Relationships:", "Common Uses:"):
        assert section in card["card_text"], f"{section} missing"


def test_glossary_is_actually_consumed():
    text = "\n".join(c["card_text"] for c in load_schema_cards())
    gloss = load_enrichment()["global_glossary"]
    assert any(v in text for v in gloss.values()), "glossary never injected into cards"


def test_cjk_survives_card_rendering():
    text = "\n".join(c["card_text"] for c in load_schema_cards())
    # The real CJK glyphs live in vendors.vendor_name's `examples` in the YAML, not in any
    # prose. Assert the actual example string round-trips into rendered card_text verbatim,
    # and that at least one CJK Unified Ideograph is present -- not just the ASCII word "CJK".
    vendor_name_col = next(
        c
        for c in load_enrichment()["tables"]["vendors"]["columns"]
        if c["name"] == "vendor_name"
    )
    cjk_example = next(e for e in vendor_name_col["examples"] if any(
        "一" <= ch <= "鿿" for ch in e
    ))
    assert cjk_example in text, "CJK example value did not survive card rendering"
    assert any("一" <= ch <= "鿿" for ch in text), "no CJK Unified Ideograph in rendered text"
