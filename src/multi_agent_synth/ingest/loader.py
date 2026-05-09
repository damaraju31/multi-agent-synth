"""Source manifest loader — dispatches to per-format ingest adapters."""

import json
from pathlib import Path

from multi_agent_synth.ingest import jsonlog, pdf, web
from multi_agent_synth.logger import get_logger
from multi_agent_synth.schemas import Chunk

log = get_logger(__name__)

# Map manifest "kind" values to source directories
_KIND_SUBDIR: dict[str, str] = {
    "pdf": "pdf",
    "web": "web",
    "jsonlog": "jsonlog",
}


def load_all_sources(manifest_path: Path) -> list[Chunk]:
    """Load every source listed in manifest.json and return all extracted Chunks.

    Dispatches each manifest entry to the matching adapter.
    Skips entries with errors and logs them without raising.
    """
    manifest_path = manifest_path.resolve()
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    with manifest_path.open("r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    sources_dir = manifest_path.parent
    all_chunks: list[Chunk] = []

    for entry in manifest.get("sources", []):
        file_id: str = entry["id"]
        kind: str = entry["kind"]
        filename: str = entry["filename"]

        subdir = _KIND_SUBDIR.get(kind)
        if subdir is None:
            log.warning("Unknown kind %r for %s — skipping", kind, file_id)
            continue

        file_path = sources_dir / subdir / filename

        try:
            if kind == "pdf":
                chunks = pdf.extract_chunks(file_path=file_path, file_id=file_id)
            elif kind == "web":
                # For pre-downloaded HTML files, read and pass as html=
                with file_path.open("r", encoding="utf-8", errors="replace") as fh:
                    html_content = fh.read()
                url = entry.get("url", "")
                chunks = web.extract_chunks(url=url, file_id=file_id, html=html_content)
            elif kind == "jsonlog":
                chunks = jsonlog.extract_chunks(file_path=file_path, file_id=file_id)
            else:
                log.warning("Unhandled kind %r for %s — skipping", kind, file_id)
                continue

            log.info(
                "Loaded %d chunks from %s (%s)",
                len(chunks),
                file_id,
                kind,
            )
            all_chunks.extend(chunks)

        except Exception as exc:
            log.error("Failed to ingest %s (%s): %s", file_id, file_path, exc, exc_info=True)
            continue

    return all_chunks
