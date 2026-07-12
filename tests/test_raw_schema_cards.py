"""Raw-card loader for the M3b enriched-vs-raw experiment (spec §5.4):
bare table/column/type listings, no enrichment content of any kind."""

from index.raw_schema_cards import load_raw_schema_cards


def test_one_raw_card_per_catalog_table(db_path):
    cards = load_raw_schema_cards(db_path)
    assert sorted(c["table"] for c in cards) == [
        "alternate_parts", "demand_forecast", "items", "po_lines",
        "price_quotations", "purchase_orders", "receipt_history", "vendors",
    ]


def test_raw_card_lists_columns_and_types_only(db_path):
    cards = {c["table"]: c["card_text"] for c in load_raw_schema_cards(db_path)}
    vendors = cards["vendors"]
    assert "Table: vendors" in vendors
    assert "vendor_id (INTEGER)" in vendors
    assert "vendor_name (TEXT)" in vendors
    # No enrichment content -- that IS the experiment.
    assert "Glossary" not in vendors
    assert "Purpose" not in vendors
    assert "Relationships" not in vendors
    assert "Common Uses" not in vendors
