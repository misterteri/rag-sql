from index.build_schema_index import build_schema_index
from index.chroma_client import get_chroma_client, get_embedding_function
from index.schema_cards import load_schema_cards


def test_build_schema_index_indexes_every_card(tmp_path):
    persist_dir = str(tmp_path / "chroma")
    build_schema_index(persist_dir=persist_dir)

    client = get_chroma_client(persist_dir)
    collection = client.get_collection("schema_cards", embedding_function=get_embedding_function())

    expected_tables = {c["table"] for c in load_schema_cards()}
    assert collection.count() == len(expected_tables)

    results = collection.query(query_texts=["vendor price quotations"], n_results=1)
    assert results["metadatas"][0][0]["table"] in expected_tables
