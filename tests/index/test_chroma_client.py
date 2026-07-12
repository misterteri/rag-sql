from index.chroma_client import get_chroma_client, get_embedding_function


def test_get_chroma_client_returns_a_working_persistent_client(tmp_path):
    client = get_chroma_client(str(tmp_path / "chroma"))
    collection = client.get_or_create_collection("smoke_test")
    assert collection.count() == 0


def test_get_embedding_function_embeds_text():
    ef = get_embedding_function()
    vectors = ef(["hello world"])
    assert len(vectors) == 1
    assert len(vectors[0]) > 0  # bge-small-en-v1.5 is 384-dim
