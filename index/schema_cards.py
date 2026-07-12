"""Schema-card rendering: the sole source of schema-card text and the
guardrail's allowed-table catalog.

Both derive from a single YAML file (``data/schema_enrichment.yaml``): a
``global_glossary`` of domain abbreviations plus a ``tables`` mapping of
per-table documentation (purpose, granularity, columns, relationships,
common_uses).

Reproduction-guide trap #3: the original system loaded ``global_glossary``
but never rendered it into any prompt. Here, ``load_schema_cards`` renders
every glossary term into a preamble prefixed onto *every* card's text, so the
abbreviations actually reach the model instead of sitting dead in memory.
"""

from __future__ import annotations

import yaml

_DEFAULT_PATH = "data/schema_enrichment.yaml"


def load_enrichment(path: str = _DEFAULT_PATH) -> dict:
    """Load and parse the schema-enrichment YAML file.

    Opened as utf-8 explicitly so CJK vendor-name documentation (and any
    other non-ASCII content) round-trips without mangling.
    """
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_table_catalog(path: str = _DEFAULT_PATH) -> set[str]:
    """Return the set of table names documented in the enrichment YAML.

    This is the single source of truth for the guardrail's allowed-table
    set (Task 6) -- it must never be hardcoded separately anywhere else.
    """
    return set(load_enrichment(path)["tables"].keys())


def _render_glossary_preamble(glossary: dict[str, str]) -> str:
    terms = "; ".join(f"{abbr} = {expansion}" for abbr, expansion in glossary.items())
    return f"Glossary: {terms}"


def _render_columns(columns: list[dict]) -> str:
    lines = []
    for c in columns:
        examples = c.get("examples") or []
        suffix = f" Examples: {', '.join(examples)}." if examples else ""
        lines.append(f"  - {c['name']} ({c['role']}): {c['description']}{suffix}")
    return "\n".join(lines)


def _render_bullets(items: list[str]) -> str:
    return "\n".join(f"  - {item}" for item in items)


def load_schema_cards(path: str = _DEFAULT_PATH) -> list[dict]:
    """Render one card per table: ``{"table": str, "card_text": str}``.

    ``card_text`` is a flat text blob with a glossary preamble (see module
    docstring) followed by Table / Purpose / Granularity / Columns /
    Relationships / Common Uses sections.
    """
    doc = load_enrichment(path)
    glossary = doc.get("global_glossary", {})
    preamble = _render_glossary_preamble(glossary)

    cards = []
    for table, meta in doc["tables"].items():
        card_text = (
            f"{preamble}\n"
            f"Table: {table}\n"
            f"Purpose: {meta['purpose'].strip()}\n"
            f"Granularity: {meta['granularity'].strip()}\n"
            f"Columns:\n{_render_columns(meta['columns'])}\n"
            f"Relationships:\n{_render_bullets(meta.get('relationships', []))}\n"
            f"Common Uses:\n{_render_bullets(meta.get('common_uses', []))}"
        )
        cards.append({"table": table, "card_text": card_text})
    return cards
