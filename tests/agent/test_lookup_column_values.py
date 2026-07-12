from unittest.mock import MagicMock

from agent.nodes.lookup_column_values import lookup_column_values


def test_lookup_column_values_returns_grounded_matches():
    fake_collection = MagicMock()
    fake_collection.query.return_value = {
        "metadatas": [[{"table": "purchase_orders", "column": "status", "value": "CLOSED"}]],
    }

    result = lookup_column_values(
        {"question": "orders that are done"}, collection=fake_collection
    )

    assert result == {
        "grounded_values": [{"table": "purchase_orders", "column": "status", "value": "CLOSED"}]
    }
