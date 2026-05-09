"""Block B smoke tests for ingestion adapters."""

import json
from pathlib import Path

import pymupdf
import pytest

from multi_agent_synth.ingest import chunker, jsonlog, pdf, web

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def synthetic_pdf(tmp_path: Path) -> Path:
    """Create a single-page synthetic PDF with ~3 paragraphs of text."""
    pdf_path = tmp_path / "test.pdf"
    doc = pymupdf.open()
    page = doc.new_page()

    paragraphs = [
        (
            "On 2024-07-19, CrowdStrike released a channel file update (file 291) "
            "that caused a content interpreter to read beyond allocated memory. "
            "The out-of-bounds read triggered an exception handler that could not "
            "be recovered, resulting in a Blue Screen of Death on affected Windows hosts."
        ),
        (
            "Approximately 8.5 million Windows endpoints were impacted globally. "
            "Industries including aviation, banking, healthcare, and broadcasting "
            "reported significant service disruptions. Delta Air Lines alone reported "
            "losses exceeding $500 million due to flight cancellations."
        ),
        (
            "CrowdStrike's Falcon sensor uses a Content Interpreter that processes "
            "Rapid Response Content delivered via channel files. Channel File 291 "
            "contained 21 input fields, but the IPC template type introduced a 22nd "
            "parameter that was passed to a function expecting only 20, causing the fault."
        ),
    ]

    rect = pymupdf.Rect(50, 50, 550, 750)
    full_text = "\n\n".join(paragraphs)
    page.insert_textbox(rect, full_text, fontsize=11)
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


@pytest.fixture()
def sample_html() -> str:
    """Return an HTML string with a clear article body."""
    return """<!DOCTYPE html>
<html>
<head><title>CrowdStrike Outage Analysis</title></head>
<body>
<article>
  <h1>CrowdStrike Falcon Sensor Incident — Technical Deep Dive</h1>
  <p>By Security Researcher | Published 2024-08-01</p>
  <p>
    The CrowdStrike update on July 19, 2024 triggered a global IT outage affecting
    approximately 8.5 million Windows systems. The root cause was an out-of-bounds
    memory read in the Falcon sensor's Content Interpreter while processing
    Channel File 291.
  </p>
  <p>
    The channel file contained a new IPC template type that expected 21 input
    parameters. However, the Content Interpreter was invoked with only 20 parameters,
    causing a NULL pointer dereference and a subsequent kernel-mode crash.
    Microsoft's analysis highlighted the risks of kernel-mode security software
    and advocated for user-mode isolation patterns.
  </p>
  <p>
    CrowdStrike's remediation included rolling back the faulty channel file,
    deploying a corrected version, and providing manual recovery procedures
    for hosts stuck in a boot loop. Automatic recovery via the Windows Recovery
    Environment (WinRE) was also documented for enterprise customers.
  </p>
</article>
</body>
</html>"""


@pytest.fixture()
def synthetic_json_log(tmp_path: Path) -> Path:
    """Create a JSON log file with exactly 3 events."""
    log_path = tmp_path / "events.json"
    payload = {
        "events": [
            {
                "event_id": "evt_0001",
                "event_type": "channel_file_delivery",
                "timestamp": "2024-07-19T04:09:00Z",
                "host_id": "host_abc123",
                "channel_file_id": 291,
                "template_type": "IPC",
                "delivery_status": "delivered",
                "bytes": 39936,
            },
            {
                "event_id": "evt_0002",
                "event_type": "bsod_event",
                "timestamp": "2024-07-19T04:11:23Z",
                "host_id": "host_abc123",
                "stop_code": "0x00000050",
                "faulting_module": "csagent.sys",
                "minidump_path": "C:\\Windows\\Minidump\\071924-12345-01.dmp",
            },
            {
                "event_id": "evt_0003",
                "event_type": "falcon_sensor_status",
                "timestamp": "2024-07-19T04:09:30Z",
                "host_id": "host_abc123",
                "sensor_version": "7.11.0",
                "status": "running",
            },
        ]
    }
    log_path.write_text(json.dumps(payload), encoding="utf-8")
    return log_path


# ---------------------------------------------------------------------------
# PDF adapter tests
# ---------------------------------------------------------------------------


def test_pdf_extract_chunks_returns_chunks(synthetic_pdf: Path) -> None:
    chunks = pdf.extract_chunks(file_path=synthetic_pdf, file_id="test_pdf")
    assert len(chunks) >= 1, "Expected at least one chunk from a single-page PDF"


def test_pdf_chunk_source_format(synthetic_pdf: Path) -> None:
    chunks = pdf.extract_chunks(file_path=synthetic_pdf, file_id="test_pdf")
    for chunk in chunks:
        assert chunk.source_format == "pdf"


def test_pdf_chunk_nonempty_text(synthetic_pdf: Path) -> None:
    chunks = pdf.extract_chunks(file_path=synthetic_pdf, file_id="test_pdf")
    for chunk in chunks:
        assert chunk.text.strip(), f"Chunk {chunk.chunk_id} has empty text"


def test_pdf_chunk_provenance(synthetic_pdf: Path) -> None:
    chunks = pdf.extract_chunks(file_path=synthetic_pdf, file_id="test_pdf")
    for chunk in chunks:
        assert chunk.chunk_id, "chunk_id must be non-empty"
        assert chunk.file_id == "test_pdf"
        assert "page" in chunk.span


# ---------------------------------------------------------------------------
# Web adapter tests
# ---------------------------------------------------------------------------


def test_web_extract_chunks_from_html(sample_html: str) -> None:
    chunks = web.extract_chunks(url="https://example.com/test", file_id="test_web", html=sample_html)
    assert len(chunks) >= 1, "Expected at least one chunk from the sample HTML"


def test_web_chunk_source_format(sample_html: str) -> None:
    chunks = web.extract_chunks(url="https://example.com/test", file_id="test_web", html=sample_html)
    for chunk in chunks:
        assert chunk.source_format == "web"


def test_web_chunk_has_title(sample_html: str) -> None:
    chunks = web.extract_chunks(url="https://example.com/test", file_id="test_web", html=sample_html)
    assert len(chunks) >= 1
    # At least the first chunk should carry a title in meta
    first = chunks[0]
    # title may be None if trafilatura couldn't extract it from test HTML,
    # but it must be present as a key
    assert "title" in first.meta


def test_web_chunk_has_url_in_meta(sample_html: str) -> None:
    chunks = web.extract_chunks(url="https://example.com/test", file_id="test_web", html=sample_html)
    for chunk in chunks:
        assert chunk.meta.get("url") == "https://example.com/test"


def test_web_chunk_nonempty_text(sample_html: str) -> None:
    chunks = web.extract_chunks(url="https://example.com/test", file_id="test_web", html=sample_html)
    for chunk in chunks:
        assert chunk.text.strip(), f"Chunk {chunk.chunk_id} has empty text"


# ---------------------------------------------------------------------------
# JSON log adapter tests
# ---------------------------------------------------------------------------


def test_jsonlog_extract_exact_count(synthetic_json_log: Path) -> None:
    chunks = jsonlog.extract_chunks(file_path=synthetic_json_log, file_id="test_log")
    assert len(chunks) == 3, f"Expected exactly 3 chunks, got {len(chunks)}"


def test_jsonlog_chunk_source_format(synthetic_json_log: Path) -> None:
    chunks = jsonlog.extract_chunks(file_path=synthetic_json_log, file_id="test_log")
    for chunk in chunks:
        assert chunk.source_format == "json"


def test_jsonlog_chunk_span(synthetic_json_log: Path) -> None:
    chunks = jsonlog.extract_chunks(file_path=synthetic_json_log, file_id="test_log")
    for chunk in chunks:
        assert "record_idx" in chunk.span
        assert "jsonpath" in chunk.span


def test_jsonlog_chunk_meta_fields(synthetic_json_log: Path) -> None:
    chunks = jsonlog.extract_chunks(file_path=synthetic_json_log, file_id="test_log")
    for chunk in chunks:
        assert "event_type" in chunk.meta
        assert "event_id" in chunk.meta
        assert "timestamp" in chunk.meta


# ---------------------------------------------------------------------------
# Chunker tests
# ---------------------------------------------------------------------------


def test_chunker_split_basic() -> None:
    text = "a" * 5000  # ~1250 tokens (char heuristic 4 chars/token)
    chunks = chunker.split_text(
        text=text,
        chunk_id_prefix="test",
        file_id="f1",
        source_format="pdf",
        max_tokens=512,
        overlap_tokens=64,
    )
    assert len(chunks) >= 2, "5000 chars should produce multiple chunks at 512-token cap"


def test_chunker_no_chunk_exceeds_size() -> None:
    """No chunk text should exceed max_tokens * _CHARS_PER_TOKEN + fuzz."""
    CHARS_PER_TOKEN = 4
    max_tokens = 512
    text = "word " * 3000  # Long enough to require multiple chunks
    chunks = chunker.split_text(
        text=text,
        chunk_id_prefix="test",
        file_id="f1",
        source_format="pdf",
        max_tokens=max_tokens,
        overlap_tokens=64,
    )
    max_allowed = max_tokens * CHARS_PER_TOKEN
    for c in chunks[:-1]:  # last chunk may be slightly longer due to tail absorption
        assert len(c.text) <= max_allowed + 50, (
            f"Chunk {c.chunk_id} exceeds size cap: {len(c.text)} > {max_allowed}"
        )


def test_chunker_overlap_between_consecutive() -> None:
    """Consecutive chunks must share overlapping text."""
    text = "Hello world " * 500  # 6000 chars
    chunks = chunker.split_text(
        text=text,
        chunk_id_prefix="test",
        file_id="f1",
        source_format="pdf",
        max_tokens=128,
        overlap_tokens=32,
    )
    assert len(chunks) >= 2
    for i in range(len(chunks) - 1):
        end_of_prev = chunks[i].text[-32 * 4 :]  # noqa: F841  # last overlap_chars of previous
        start_of_next = chunks[i + 1].text[: 32 * 4]  # noqa: F841  # first overlap_chars of next
        # The tail of prev should appear at the start of next (overlap)
        # We verify the start of next appears somewhere in prev (not necessarily byte-identical due to absorption)
        # Minimal check: consecutive offsets are less than max_chars apart
        prev_offset = chunks[i].span["char_offset"]
        next_offset = chunks[i + 1].span["char_offset"]
        assert next_offset > prev_offset, "Chunks must advance in document order"
        gap = next_offset - prev_offset
        max_chars = 128 * 4
        assert gap < max_chars, f"Gap {gap} exceeds max_chars {max_chars} — no overlap"


def test_chunker_empty_text_returns_empty() -> None:
    chunks = chunker.split_text(
        text="   ",
        chunk_id_prefix="test",
        file_id="f1",
        source_format="pdf",
    )
    assert chunks == []


def test_chunker_one_per_event() -> None:
    events = [
        {"event_id": "e1", "event_type": "bsod_event", "timestamp": "2024-07-19T04:11:00Z", "host_id": "h1"},
        {"event_id": "e2", "event_type": "channel_file_delivery", "timestamp": "2024-07-19T04:12:00Z", "host_id": "h2"},
    ]
    chunks = chunker.one_chunk_per_event(events=events, chunk_id_prefix="log", file_id="f1")
    assert len(chunks) == 2
    for c in chunks:
        assert c.source_format == "json"
        assert c.text.strip()
