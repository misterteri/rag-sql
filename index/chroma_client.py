"""Shared Chroma client + embedding function -- every index-build script
and every retrieval node in agent/nodes/ imports from here rather than
constructing its own chromadb.PersistentClient or embedding function, so
the persist directory and the model name are each declared exactly once.
"""

from __future__ import annotations

import chromadb
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction

_DEFAULT_PERSIST_DIR = "index/chroma_db"
_MODEL_NAME = "BAAI/bge-small-en-v1.5"


def get_chroma_client(persist_dir: str = _DEFAULT_PERSIST_DIR) -> chromadb.ClientAPI:
    return chromadb.PersistentClient(path=persist_dir)


def get_embedding_function() -> SentenceTransformerEmbeddingFunction:
    return SentenceTransformerEmbeddingFunction(model_name=_MODEL_NAME)
