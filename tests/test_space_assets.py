"""Committed ER-diagram asset contract (design doc
2026-07-12-space-ux-polish-design.md §6). CI never renders Mermaid: these
tests pin that the committed SVG exists and that the committed .mmd source
still covers all 8 tables and all 8 FK edges, so schema drift is caught
without Node ever running in CI.
"""

from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "space" / "assets"

TABLES = [
    "vendors", "items", "alternate_parts", "price_quotations",
    "purchase_orders", "po_lines", "receipt_history", "demand_forecast",
]

FK_EDGES = [
    ("vendors", "price_quotations"),
    ("vendors", "purchase_orders"),
    ("items", "price_quotations"),
    ("items", "alternate_parts"),
    ("items", "po_lines"),
    ("items", "demand_forecast"),
    ("purchase_orders", "po_lines"),
    ("po_lines", "receipt_history"),
]


def _mmd() -> str:
    return (ASSETS / "schema_er.mmd").read_text(encoding="utf-8")


def test_mmd_declares_all_eight_entities_with_attributes():
    src = _mmd()
    for table in TABLES:
        assert f"{table} {{" in src, f"missing entity block for {table}"


def test_mmd_declares_all_eight_fk_edges():
    src = _mmd()
    lines = [ln.strip() for ln in src.splitlines()]
    for parent, child in FK_EDGES:
        assert any(
            ln.startswith(f"{parent} ") and f" {child} " in f"{ln} " and "--" in ln
            for ln in lines
        ), f"missing relationship {parent} -> {child}"


def test_mmd_marks_the_two_master_tables():
    src = _mmd()
    assert "classDef master" in src
    assert "class vendors,items master" in src


def test_svg_is_committed_valid_and_script_free():
    svg_path = ASSETS / "schema_er.svg"
    assert svg_path.is_file(), "run space/render_er_diagram.sh and commit the SVG"
    svg = svg_path.read_text(encoding="utf-8")
    assert "<svg" in svg[:2048]
    assert len(svg) > 10_000, "suspiciously small — render probably failed"
    assert "<script" not in svg  # static asset served to visitors: no JS


def test_svg_carries_real_column_names():
    svg = (ASSETS / "schema_er.svg").read_text(encoding="utf-8")
    for column in ("vendor_name", "item_code", "po_line_id", "forecast_qty"):
        assert column in svg
