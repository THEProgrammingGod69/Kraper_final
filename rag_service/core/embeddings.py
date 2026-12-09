"""
The one place the embedding model is constructed (fastembed, ONNX, no torch).

Ingestion and retrieval must use the same model, so both go through here.
Run directly to download the model into EMBEDDING_CACHE_DIR ahead of time
(done in the Render buildCommand, so cold starts skip the ~90MB download):
    python core/embeddings.py
"""

import os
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


def cpu_limit():
    """The container's CPU quota in cores (Render free: 0.1), or None when unlimited/unknown."""
    try:
        quota, period = Path('/sys/fs/cgroup/cpu.max').read_text().split()[:2]      # cgroup v2
        return None if quota == 'max' else int(quota) / int(period)
    except (OSError, ValueError):
        pass
    try:
        quota = int(Path('/sys/fs/cgroup/cpu/cpu.cfs_quota_us').read_text())     # cgroup v1
        period = int(Path('/sys/fs/cgroup/cpu/cpu.cfs_period_us').read_text())
        return None if quota <= 0 else quota / period
    except (OSError, ValueError):
        return None


def embed_threads():
    """
    ONNX Runtime starts one thread per core it can see, and a container sees every
    core of the host. Under a 0.1-CPU quota those threads fight over the slice, so
    embedding crawls and starves the web threads (Render then fails the health
    check and restarts the service). Use the quota, at least one; EMBED_THREADS
    overrides. None (ONNX's default) when there is no quota, as on a laptop.
    """
    if os.environ.get('EMBED_THREADS'):
        return max(1, int(os.environ['EMBED_THREADS']))
    limit = cpu_limit()
    return None if limit is None else max(1, int(limit))


def runtime_info():
    """Resident memory and CPU figures for /health (memory only on Linux)."""
    rss = None
    try:
        for line in Path('/proc/self/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                rss = round(int(line.split()[1]) / 1024)
    except (OSError, ValueError):
        pass
    return {'memory_mb': rss, 'cpu_limit': cpu_limit(), 'embed_threads': embed_threads()}


def get_embeddings():
    from fastembed import TextEmbedding

    threads = embed_threads()
    if threads:
        try:                       # FAISS (OpenMP) has the same problem
            import faiss
            faiss.omp_set_num_threads(threads)
        except Exception:
            pass
    model = TextEmbedding(
        model_name=settings.EMBEDDING_MODEL,
        cache_dir=str(settings.EMBEDDING_CACHE_DIR),
        enable_cpu_mem_arena=False,
        threads=threads,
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
