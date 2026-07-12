from index.build_value_index import CATEGORICAL_COLUMNS, build_value_index
from index.chroma_client import get_chroma_client, get_embedding_function


def test_categorical_columns_covers_the_known_enum_like_columns():
    assert ("purchase_orders", "status") in CATEGORICAL_COLUMNS
    assert ("vendors", "country") in CATEGORICAL_COLUMNS
    assert ("vendors", "currency") in CATEGORICAL_COLUMNS
    assert ("items", "category") in CATEGORICAL_COLUMNS
    assert ("items", "uom") in CATEGORICAL_COLUMNS


def test_build_value_index_indexes_real_status_values(db_path, tmp_path):
    persist_dir = str(tmp_path / "chroma")
    build_value_index(db_path=db_path, persist_dir=persist_dir)

    client = get_chroma_client(persist_dir)
    collection = client.get_collection("column_values", embedding_function=get_embedding_function())

    results = collection.query(
        query_texts=["orders that are done or completed"], n_results=4
    )
    values = {m["value"] for m in results["metadatas"][0]}
    # The real vocabulary is OPEN/CLOSED/PARTIAL/CANCELLED -- there is no
    # "COMPLETED". This is exactly the hallucination the index must ground
    # away: a dense query for "done/completed" should surface CLOSED.
    assert "CLOSED" in values
