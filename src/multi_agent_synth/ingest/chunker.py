"""Text splitting and per-event chunking utilities.

Token count approximation: 1 token ≈ 4 characters (English prose heuristic).
This avoids adding tiktoken to the dependency set for chunking alone.
"""

from multi_agent_synth.schemas import Chunk

_CHARS_PER_TOKEN = 4


def split_text(
    text: str,
    chunk_id_prefix: str,
    file_id: str,
    source_format: str,
    max_tokens: int = 512,
    overlap_tokens: int = 64,
    meta: dict | None = None,
) -> list[Chunk]:
    """Split text into overlapping token-bounded chunks.

    Returns a list of Chunk objects. Chunk IDs are sequential:
    ``{chunk_id_prefix}::seg{n}``.
    """
    if meta is None:
        meta = {}

    max_chars = max_tokens * _CHARS_PER_TOKEN
    overlap_chars = overlap_tokens * _CHARS_PER_TOKEN

    if not text.strip():
        return []

    # Walk forward through text, emitting windows
    chunks: list[Chunk] = []
    start = 0
    idx = 0

    while start < len(text):
        end = start + max_chars
        segment = text[start:end]

        if not segment.strip():
            break

        chunk_id = f"{chunk_id_prefix}::seg{idx}"
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                file_id=file_id,
                source_format=source_format,  # type: ignore[arg-type]
                text=segment,
                span={"char_offset": start},
                meta=meta,
            )
        )
        idx += 1

        # Advance by (max_chars - overlap_chars); but if that doesn't progress, break
        step = max_chars - overlap_chars
        if step <= 0:
            break
        start += step

        # If remaining text is shorter than overlap, absorb it into the last chunk
        if start < len(text) and len(text) - start <= overlap_chars:
            remaining = text[start:]
            if remaining.strip():
                # Extend the last chunk rather than emit a tiny stub
                last = chunks[-1]
                chunks[-1] = Chunk(
                    chunk_id=last.chunk_id,
                    file_id=last.file_id,
                    source_format=last.source_format,
                    text=last.text + remaining,
                    span=last.span,
                    meta=last.meta,
                )
            break

    return chunks


def one_chunk_per_event(
    events: list[dict],
    chunk_id_prefix: str,
    file_id: str,
) -> list[Chunk]:
    """Emit exactly one Chunk per JSON log event record.

    Renders each event as a deterministic markdown string so the Researcher
    LLM sees human-readable structured text rather than raw JSON.
    """
    chunks: list[Chunk] = []
    for idx, event in enumerate(events):
        event_id = str(event.get("event_id", f"evt_{idx:04d}"))
        event_type = str(event.get("event_type", "unknown"))
        timestamp = str(event.get("timestamp", ""))
        host_id = str(event.get("host_id", ""))

        # Build deterministic markdown representation
        lines = [f"**{event_type}** at {timestamp}", ""]
        for key, value in event.items():
            if key in ("event_type", "timestamp"):
                continue
            lines.append(f"- {key}: {value}")

        text = "\n".join(lines)
        # event_id already contains the full id (e.g., "evt_0037"); don't double-prefix
        chunk_id = f"{chunk_id_prefix}::{event_id}"

        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                file_id=file_id,
                source_format="json",
                text=text,
                span={"record_idx": idx, "jsonpath": f"$.events[{idx}]"},
                meta={
                    "event_type": event_type,
                    "event_id": event_id,
                    "timestamp": timestamp,
                    "host_id": host_id,
                },
            )
        )

    return chunks
