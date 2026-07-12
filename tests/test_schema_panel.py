"""About-this-data panel contract (design doc
2026-07-12-space-ux-polish-design.md §3): the committed diagram is where the
panel expects it, the table guide names every table, and the grouped example
chips are a pure re-presentation of the frozen EXAMPLE_QUESTIONS list.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "space"))
import app
import schema_panel

TABLES = [
    "vendors", "items", "alternate_parts", "price_quotations",
    "purchase_orders", "po_lines", "receipt_history", "demand_forecast",
]


def test_panel_points_at_the_committed_svg():
    assert schema_panel.ER_DIAGRAM_PATH.is_file()
    assert schema_panel.ER_DIAGRAM_PATH.name == "schema_er.svg"


def test_table_guide_names_all_eight_tables_and_marks_masters():
    for table in TABLES:
        assert table in schema_panel.TABLE_GUIDE_MD
    assert "**vendors**" in schema_panel.TABLE_GUIDE_MD
    assert "**items**" in schema_panel.TABLE_GUIDE_MD


def test_example_groups_partition_the_frozen_list():
    flattened = [q for qs in app.EXAMPLE_GROUPS.values() for q in qs]
    assert flattened == app.EXAMPLE_QUESTIONS  # same strings, same order, none lost
    assert list(app.EXAMPLE_GROUPS) == ["Vendors", "Items", "Quotes & orders"]


def test_build_demo_constructs_with_panel(monkeypatch):
    # Layout smoke test: no server launch, just Blocks construction.
    monkeypatch.setenv("GRADIO_ANALYTICS_ENABLED", "False")  # never touch the network
    demo = app.build_demo()
    assert demo is not None
