"""Web ingestion adapter using trafilatura."""

import trafilatura

from multi_agent_synth.ingest.chunker import split_text
from multi_agent_synth.logger import get_logger
from multi_agent_synth.schemas import Chunk

log = get_logger(__name__)


def extract_chunks(url: str, file_id: str, html: str | None = None) -> list[Chunk]:
    """Extract article text from HTML using trafilatura.

    ``html`` may be a pre-downloaded HTML string. If None, fetches via
    ``trafilatura.fetch_url(url)``.

    with_metadata=True is REQUIRED — without it title/author/date are silently
    omitted (verified divergence 2026-05-08, verification-D.md §K2).
    """
    if html is None:
        log.info("Fetching URL: %s (file_id=%s)", url, file_id)
        html = trafilatura.fetch_url(url)
        if not html:
            log.warning("fetch_url returned empty for %s — skipping", url)
            return []

    result = trafilatura.extract(
        html,
        favor_precision=True,
        output_format="markdown",
        with_metadata=True,  # REQUIRED: without this, title/author/date are None
        include_comments=False,
        include_tables=True,
    )

    if not result:
        log.warning("trafilatura.extract returned empty for %s — skipping", url)
        return []

    # trafilatura returns a plain string when output_format='markdown'.
    # Metadata fields are available by re-calling extract with output_format='json'.
    meta_result = trafilatura.extract(
        html,
        favor_precision=True,
        output_format="json",
        with_metadata=True,
        include_comments=False,
        include_tables=True,
    )

    title: str | None = None
    author: str | None = None
    published_at: str | None = None

    if meta_result:
        import json as _json

        try:
            meta_dict = _json.loads(meta_result)
            title = meta_dict.get("title") or None
            author = meta_dict.get("author") or None
            published_at = meta_dict.get("date") or None
        except (_json.JSONDecodeError, AttributeError):
            pass

    web_meta = {
        "title": title,
        "url": url,
        "author": author,
        "published_at": published_at,
    }

    chunks = split_text(
        text=result,
        chunk_id_prefix=file_id,
        file_id=file_id,
        source_format="web",
        max_tokens=512,
        overlap_tokens=64,
        meta=web_meta,
    )

    log.info("Web %s: extracted %d chunks (title=%r)", file_id, len(chunks), title)
    return chunks


def fetch_and_extract(url: str, file_id: str) -> list[Chunk]:
    """Fetch ``url`` and extract chunks. Convenience wrapper for fetch_sources.py."""
    return extract_chunks(url=url, file_id=file_id, html=None)
