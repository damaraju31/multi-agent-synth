"""PDF ingestion adapter using PyMuPDF4LLM."""

from pathlib import Path

import pymupdf4llm

from multi_agent_synth.ingest.chunker import split_text
from multi_agent_synth.logger import get_logger
from multi_agent_synth.schemas import Chunk

log = get_logger(__name__)


def extract_chunks(file_path: Path, file_id: str) -> list[Chunk]:
    """Extract chunks from a PDF using PyMuPDF4LLM with page_chunks=True.

    Each page's markdown text is split further at ~512 tokens / 64 overlap.
    Chunk IDs follow the pattern ``{file_id}::p{page_num}::seg{n}``.
    """
    log.info("Extracting PDF: %s (file_id=%s)", file_path, file_id)

    page_dicts = pymupdf4llm.to_markdown(str(file_path), page_chunks=True)

    all_chunks: list[Chunk] = []
    page_count = len(page_dicts)

    for page_dict in page_dicts:
        text: str = page_dict.get("text", "")
        meta_raw: dict = page_dict.get("metadata", {})

        page_num: int = meta_raw.get("page_number", 0)
        chunk_id_prefix = f"{file_id}::p{page_num}"

        page_meta = {
            "file_id": file_id,
            "file_name": file_path.name,
            "page_count": page_count,
            "page_number": page_num,
        }

        sub_chunks = split_text(
            text=text,
            chunk_id_prefix=chunk_id_prefix,
            file_id=file_id,
            source_format="pdf",
            max_tokens=512,
            overlap_tokens=64,
            meta=page_meta,
        )

        # Ensure page is always present in span
        for chunk in sub_chunks:
            chunk.span["page"] = page_num

        all_chunks.extend(sub_chunks)

    log.info("PDF %s: extracted %d chunks from %d pages", file_id, len(all_chunks), page_count)
    return all_chunks
