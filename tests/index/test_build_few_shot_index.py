from index.build_few_shot_index import build_few_shot_index
from index.chroma_client import get_chroma_client, get_embedding_function
from index.few_shot import load_few_shot


def test_build_few_shot_index_indexes_every_example(tmp_path):
    persist_dir = str(tmp_path / "chroma")
    build_few_shot_index(persist_dir=persist_dir)

    client = get_chroma_client(persist_dir)
    collection = client.get_collection("few_shot_examples", embedding_function=get_embedding_function())

    assert collection.count() == len(load_few_shot())
