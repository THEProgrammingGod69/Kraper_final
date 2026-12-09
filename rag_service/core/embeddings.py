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


# ONNX Runtime normally keeps the working memory of the largest batch it has run
# (its CPU arena) and never hands it back. With fastembed's default of 256 texts a
# batch, the first journal or idea search grew the 512MB Render worker by ~250MB
# and got it killed. Batches of 16 and no arena keep each search's memory
# temporary (a ~25MB peak), at no measurable cost in speed.
EMBED_BATCH_SIZE = 16


def get_embeddings():
    from fastembed import TextEmbedding

    model = TextEmbedding(
        model_name=settings.EMBEDDING_MODEL,
        cache_dir=str(settings.EMBEDDING_CACHE_DIR),
        enable_cpu_mem_arena=False,
    )
    # model_construct skips the wrapper's validator, which would load a second
    # copy of the model with the arena on.
    return FastEmbedEmbeddings.model_construct(
        model_name=settings.EMBEDDING_MODEL,
        cache_dir=str(settings.EMBEDDING_CACHE_DIR),
        batch_size=EMBED_BATCH_SIZE,
        model=model,
    )


if __name__ == '__main__':
    get_embeddings()
    print(f"Embedding model {settings.EMBEDDING_MODEL} ready in {settings.EMBEDDING_CACHE_DIR}")
