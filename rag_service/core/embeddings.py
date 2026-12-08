"""
The one place the embedding model is constructed (fastembed, ONNX, no torch).

Ingestion and retrieval must use the same model, so both go through here.
Run directly to download the model into EMBEDDING_CACHE_DIR ahead of time
(done in the Render buildCommand, so cold starts skip the ~90MB download):
    python core/embeddings.py
"""

import sys
from pathlib import Path

from langchain_community.embeddings import FastEmbedEmbeddings

sys.path.append(str(Path(__file__).parent.parent))

from config.settings import settings  # noqa: E402


def get_embeddings():
    return FastEmbedEmbeddings(
        model_name=settings.EMBEDDING_MODEL,
        cache_dir=str(settings.EMBEDDING_CACHE_DIR),
    )


if __name__ == '__main__':
    get_embeddings()
    print(f"Embedding model {settings.EMBEDDING_MODEL} ready in {settings.EMBEDDING_CACHE_DIR}")
