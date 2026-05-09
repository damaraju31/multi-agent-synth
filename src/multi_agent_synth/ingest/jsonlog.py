"""JSON log ingestion adapter using jsonpath-ng."""

import json
from pathlib import Path

from jsonpath_ng import parse as jsonpath_parse

from multi_agent_synth.ingest.chunker import one_chunk_per_event
from multi_agent_synth.logger import get_logger
from multi_agent_synth.schemas import Chunk

log = get_logger(__name__)


def extract_chunks(file_path: Path, file_id: str) -> list[Chunk]:
    """Extract one Chunk per event from a structured JSON log file.

    Uses ``$.events[*]`` JSONPath to locate event records.
    Emits Chunk(source_format='json') with span={record_idx, jsonpath}
    and meta from event fields.
    """
    log.info("Extracting JSON log: %s (file_id=%s)", file_path, file_id)

    with file_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    jsonpath_expr = jsonpath_parse("$.events[*]")
    matches = jsonpath_expr.find(data)
    events = [m.value for m in matches]

    if not events:
        log.warning("No events found at $.events[*] in %s", file_path)
        return []

    chunks = one_chunk_per_event(
        events=events,
        chunk_id_prefix=file_id,
        file_id=file_id,
    )

    log.info("JSON log %s: extracted %d chunks", file_id, len(chunks))
    return chunks
