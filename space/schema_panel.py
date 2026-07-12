"""Static "About this data" panel: pre-rendered ER diagram + table guide
(design doc 2026-07-12-space-ux-polish-design.md §3). Import-light on
purpose (pathlib + gradio only): tests import space/app.py directly, and
app.py imports this module at import time.
"""
from pathlib import Path

import gradio as gr

ER_DIAGRAM_PATH = Path(__file__).resolve().parent / "assets" / "schema_er.svg"

TABLE_GUIDE_MD = """\
**Two master tables** — everything else hangs off them:

| Table | One row per | Hangs off |
|---|---|---|
| **vendors** ⭐ | supplier the company can buy from | — |
| **items** ⭐ | purchasable part (SKU), with code, category, unit | — |
| alternate_parts | approved substitute pair | items |
| price_quotations | vendor price quote for an item on a date | vendors + items |
| purchase_orders | PO header (vendor, date, status) | vendors |
| po_lines | PO line: item, quantity, unit price | purchase_orders + items |
| receipt_history | goods-receipt event against a PO line | po_lines |
| demand_forecast | forecasted monthly demand for an item | items |
"""


def render_schema_panel() -> gr.Accordion:
    """Collapsed by default: the descriptive label invites the click without
    pushing the question box below the fold (spec §2's page contract)."""
    with gr.Accordion("About this data — 8 tables, ER map, what to ask", open=False) as panel:
        gr.Image(
            value=str(ER_DIAGRAM_PATH),
            type="filepath",
            show_label=False,
            interactive=False,
            show_download_button=False,
            show_fullscreen_button=True,  # readable on small screens
            elem_id="er-diagram",
        )
        gr.Markdown(TABLE_GUIDE_MD)
    return panel
