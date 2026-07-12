"""Raw schema cards for the M3b enriched-vs-raw experiment (M3b spec §5.4):
bare table/column/type listings read live from the SQLite schema -- no
glossary preamble, no purpose/granularity prose, no relationships, no
examples, no common-uses. The table LIST still comes from
load_table_catalog() (the single source of truth for the 8 allowed
names); only the card CONTENT is raw.

Build-time-only DB access, same trust relationship as
index/build_value_index.py: table names come from the committed YAML
catalog, never from user or model input.
"""

from __future__ import annotations

import sqlite3

from index.schema_cards import load_table_catalog


def load_raw_schema_cards(db_path: str = "data/db.sqlite") -> list[dict]:
    """One ``{"table", "card_text"}`` card per catalog table: the table
    name plus its columns with declared SQLite types, nothing else."""
    con = sqlite3.connect(db_path)
    try:
        cards = []
        for table in sorted(load_table_catalog()):
            columns = con.execute(f"PRAGMA table_info({table})").fetchall()
            col_lines = "\n".join(f"  - {c[1]} ({c[2]})" for c in columns)
            cards.append(
                {"table": table, "card_text": f"Table: {table}\nColumns:\n{col_lines}"}
            )
        return cards
    finally:
        con.close()
