from unittest.mock import MagicMock

from agent.nodes.search_schema import search_schema, full_schema_cards


def test_search_schema_returns_top_k_cards_from_the_collection():
    fake_collection = MagicMock()
    fake_collection.query.return_value = {
        "metadatas": [[{"table": "vendors", "card_text": "Table: vendors..."}]],
    }

    result = search_schema({"question": "which vendors are in Taiwan?"}, collection=fake_collection)

    assert result == {"schema_cards": [{"table": "vendors", "card_text": "Table: vendors..."}]}
    fake_collection.query.assert_called_once()
    _, kwargs = fake_collection.query.call_args
    assert kwargs["query_texts"] == ["which vendors are in Taiwan?"]


def test_full_schema_cards_returns_all_eight_enriched_cards():
    result = full_schema_cards({"question": "anything at all"})

    tables = sorted(c["table"] for c in result["schema_cards"])
    assert tables == [
        "alternate_parts", "demand_forecast", "items", "po_lines",
        "price_quotations", "purchase_orders", "receipt_history", "vendors",
    ]
    vendors_card = next(c for c in result["schema_cards"] if c["table"] == "vendors")
    # Enrichment content is PRESERVED here -- exp 3 (raw cards) is the
    # variant that strips it; exp 1 only bypasses retrieval.
    assert "Glossary:" in vendors_card["card_text"]


def test_search_schema_requests_the_given_collection_name(monkeypatch):
    import agent.nodes.search_schema as node

    requested = {}

    class _FakeClient:
        def get_collection(self, name, embedding_function=None):
            requested["name"] = name
            fake = MagicMock()
            fake.query.return_value = {
                "metadatas": [[{"table": "vendors", "card_text": "Table: vendors\nColumns:..."}]]
            }
            return fake

    monkeypatch.setattr(node, "get_chroma_client", lambda: _FakeClient())
    monkeypatch.setattr(node, "get_embedding_function", lambda: None)

    node.search_schema({"question": "q"}, collection_name="schema_cards_raw")
    assert requested["name"] == "schema_cards_raw"

    node.search_schema({"question": "q"})  # default is unchanged
    assert requested["name"] == "schema_cards"
