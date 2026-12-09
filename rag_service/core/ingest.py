"""
PDF Ingestion & FAISS Index Creation

Loads every PDF in data/pdfs, splits it into chunks, embeds them with fastembed
(ONNX, no torch) and saves a FAISS store plus index_meta.json.

Every chunk carries the metadata real citations are built from:
    source  - PDF filename, e.g. '68_Attention Is All You Need.pdf'
    page    - 1-based page number within that PDF
    title   - paper title, or None when it cannot be determined reliably

Titles come from data/pdfs/titles.json (hand-checked against each PDF's first
page), falling back to the PDF's /Title metadata when it looks like a real
title. Add an entry to titles.json whenever a PDF is added to the corpus.

It also writes the plagiarism checker's two indexes over the same chunks
(core/plagiarism.py): fingerprints.npz for copied text, and
sentence_vectors.npz, every chunk sentence embedded once for the paraphrase
step.

The built index (~40MB) is committed and shipped as-is, not built at deploy.
Re-run and commit data/faiss_index/ whenever the PDFs, titles.json, the
embedding model or the chunk settings change:
    python core/ingest.py        (from rag_service/)
"""

import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Add parent directory to path for imports
sys.path.append(str(Path(__file__).parent.parent))

from config.log import configure_logging

configure_logging()

from langchain_community.document_loaders import PyPDFLoader
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from config.settings import settings
from core.embeddings import get_embeddings
from core.plagiarism import save_fingerprints, save_sentence_vectors

logger = logging.getLogger("ingest")

# Configuration
PDF_DIR = settings.PDF_DIRECTORY
FAISS_INDEX_PATH = settings.FAISS_INDEX_PATH
EMBEDDING_MODEL = settings.EMBEDDING_MODEL
CHUNK_SIZE = settings.CHUNK_SIZE
CHUNK_OVERLAP = settings.CHUNK_OVERLAP

TITLES_FILE = 'titles.json'
INDEX_META_FILE = 'index_meta.json'

# /Title values that are tool artefacts rather than titles ('blei03a.dvi',
# 'Microsoft Word - x.docx', arXiv stamps, ...).
_JUNK_TITLE = re.compile(r'(\.dvi|\.docx?|\.tex|\.pdf|^arxiv:|microsoft word|untitled|^proceedings of)', re.I)


def load_title_manifest(directory):
    path = Path(directory) / TITLES_FILE
    if not path.exists():
        logger.warning("No %s in %s; titles will come from PDF metadata only", TITLES_FILE, directory)
        return {}
    return json.loads(path.read_text(encoding='utf-8'))


def _metadata_title(raw):
    """The PDF's /Title if it plausibly is the paper title, else None."""
    title = (raw or '').strip()
    if len(title.split()) < 3 or _JUNK_TITLE.search(title):
        return None
    return title


def load_pdfs(directory):
    """
    Load all PDF files from the specified directory

    Args:
        directory (Path): Path to PDF directory

    Returns:
        list: One Document per page, with source/page/title metadata
    """
    logger.info("Loading PDFs from: %s", directory)

    pdf_files = sorted(Path(directory).glob('*.pdf'))

    if not pdf_files:
        raise ValueError(f"No PDF files found in {directory}")

    logger.info("Found %d PDF files", len(pdf_files))

    titles = load_title_manifest(directory)
    all_documents = []
    untitled = []

    for pdf_path in pdf_files:
        try:
            pages = PyPDFLoader(str(pdf_path)).load()
        except Exception as e:
            logger.error("Error loading %s: %s", pdf_path.name, e)
            continue

        title = titles.get(pdf_path.name)
        if not title and pages:
            title = _metadata_title(pages[0].metadata.get('title'))
        if not title:
            untitled.append(pdf_path.name)

        for page in pages:
            if not page.page_content.strip():
                continue
            # Replace the loader's metadata (absolute paths, producer, dates...)
            # with exactly the fields downstream code relies on.
            all_documents.append(Document(
                page_content=page.page_content,
                metadata={
                    'source': pdf_path.name,
                    'page': int(page.metadata.get('page', 0)) + 1,
                    'title': title,
                },
            ))
        logger.info("Loaded %s (%d pages)", pdf_path.name, len(pages))

    if untitled:
        logger.warning("No reliable title for %d PDF(s), add them to %s: %s", len(untitled), TITLES_FILE, untitled)
    logger.info("Total pages loaded: %d", len(all_documents))
    return all_documents


def chunk_documents(documents, chunk_size=1000, chunk_overlap=200):
    """
    Split documents into smaller chunks for better retrieval. Each chunk keeps
    its page's metadata.
    """
    logger.info("Chunking documents (size=%d, overlap=%d)", chunk_size, chunk_overlap)

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        length_function=len,
        separators=["\n\n", "\n", ". ", " ", ""]
    )

    chunks = text_splitter.split_documents(documents)

    logger.info("Created %d chunks", len(chunks))
    return chunks


def create_faiss_index(chunks, index_path):
    """
    Create FAISS vector store from document chunks and save it to index_path
    """
    logger.info("Creating embeddings with model: %s (this may take several minutes)", EMBEDDING_MODEL)

    # ONNX via fastembed, no GPU or torch required
    embeddings = get_embeddings()

    logger.info("Building FAISS index")
    vectorstore = FAISS.from_documents(chunks, embeddings)

    logger.info("Saving index to: %s", index_path)
    Path(index_path).mkdir(parents=True, exist_ok=True)
    vectorstore.save_local(str(index_path))

    logger.info("FAISS index created and saved")
    return vectorstore


def write_index_meta(index_path, pdf_count, chunks):
    """Facts about the build, read by /health/rag and checked at load time."""
    meta = {
        'embedding_model': EMBEDDING_MODEL,
        'chunk_size': CHUNK_SIZE,
        'chunk_overlap': CHUNK_OVERLAP,
        'chunk_count': len(chunks),
        'pdf_count': pdf_count,
        'titled_chunks': sum(1 for c in chunks if c.metadata.get('title')),
        'built_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }
    (Path(index_path) / INDEX_META_FILE).write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
    return meta


def main():
    """
    Main ingestion pipeline
    """
    logger.info("PDF ingestion & FAISS index creation")
    started = time.monotonic()

    try:
        documents = load_pdfs(PDF_DIR)
        chunks = chunk_documents(documents, CHUNK_SIZE, CHUNK_OVERLAP)
        vectorstore = create_faiss_index(chunks, FAISS_INDEX_PATH)
        save_fingerprints(vectorstore, FAISS_INDEX_PATH)
        save_sentence_vectors(vectorstore, FAISS_INDEX_PATH)
        meta =write_index_meta(FAISS_INDEX_PATH, len({d.metadata['source'] for d in documents}), chunks)

        logger.info(
            "Ingestion complete in %.0fs: %d PDFs, %d pages, %d chunks, index at %s",
            time.monotonic() - started, meta['pdf_count'], len(documents), len(chunks), FAISS_INDEX_PATH,
        )

    except Exception as e:
        logger.error("Ingestion failed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
