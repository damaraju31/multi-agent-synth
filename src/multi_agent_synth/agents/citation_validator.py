"""Post-render citation validator — verifies every footnote maps to a known chunk_id.

Validates:
  1. Every [^marker] in report_md resolves to a real chunk_id in the run's chunk pool.
  2. Unused chunks in pool are listed as a warning (not a failure).

The validator does NOT raise on failure — it logs and writes a citation_audit.json.
The audit is later merged into report.audit.json by the CLI.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from multi_agent_synth.schemas import Chunk
from multi_agent_synth.state import OverallState
from multi_agent_synth.trace.events import NodeEvent

logger = logging.getLogger(__name__)

_VALIDATOR_ROLE = "citation_validator"


async def citation_validator_node(state: OverallState) -> dict[str, Any]:
    """Verify every [^cN] marker in report_md resolves to a known chunk_id.

    Writes citation_audit.json to data/runs/<run_id>/citation_audit.json.
    Returns {} (does not modify state — emits audit + log only).
    """
    cfg: Any = state.get("_run_config")

    from multi_agent_synth.graph import _should_stop_at

    if _should_stop_at(cfg, "citation_validator"):
        logger.info(
            "citation_validator_node: stop_after=%s — skipping",
            getattr(cfg, "stop_after", None),
        )
        return {}

    start_ts = time.time()

    report_md: str = state.get("report_md") or ""
    chunks: list[Chunk] = list(state.get("chunks", []))
    run_id: str = state.get("run_id", "unknown")

    chunk_ids: set[str] = {c.chunk_id for c in chunks}

    # Parse all [^marker] occurrences from the report.
    # Marker bodies cannot contain ']' or newlines — bounding the regex this way
    # prevents pathological captures when the synthesizer emits an unterminated
    # '[^...' (we've seen Gemini/Sonnet truncate marker tokens at finish_reason).
    # Such broken markers simply don't match — a downstream issue but not a
    # validator runaway.
    markers_in_md: set[str] = set(re.findall(r"\[\^([^\]\n]+?)\]", report_md))

    unknown = sorted(markers_in_md - chunk_ids)
    used = sorted(markers_in_md & chunk_ids)
    unused_in_pool = sorted(chunk_ids - markers_in_md)

    validation_passed = len(unknown) == 0

    audit: dict[str, Any] = {
        "validation_passed": validation_passed,
        "n_markers": len(markers_in_md),
        "n_unknown": len(unknown),
        "unknown_markers": unknown,
        "n_chunks_in_pool": len(chunk_ids),
        "n_chunks_cited": len(used),
        "n_chunks_unused": len(unused_in_pool),
    }

    # Determine audit path
    audit_path_override = state.get("_audit_path")
    if audit_path_override:
        audit_path = Path(audit_path_override)
    else:
        settings = getattr(cfg, "settings", None) if cfg else None
        if settings is not None and hasattr(settings, "runs_dir"):
            run_dir = Path(settings.runs_dir) / run_id
        else:
            run_dir = Path("data/runs") / run_id
        audit_path = run_dir / "citation_audit.json"

    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    end_ts = time.time()

    if not validation_passed:
        logger.error(
            "Citation validation FAILED. %d unknown markers: %s",
            len(unknown),
            unknown[:10],
        )
    else:
        logger.info(
            "Citation validation passed: %d markers, %d chunks cited, %d unused.",
            len(markers_in_md),
            len(used),
            len(unused_in_pool),
        )

    await _write_node_event(
        cfg=cfg,
        start_ts=start_ts,
        end_ts=end_ts,
        n_markers=len(markers_in_md),
        n_unknown=len(unknown),
        n_cited=len(used),
        n_unused=len(unused_in_pool),
        validation_passed=validation_passed,
    )

    return {}


# ---------------------------------------------------------------------------
# Legacy helper (used by tests and potentially other callers)
# ---------------------------------------------------------------------------


def validate_citations(report_md: str, chunk_pool: list[Chunk]) -> list[str]:
    """Parse [^chunk_id] markers from report_md and verify each exists in chunk_pool.

    Returns a list of unknown chunk_ids found in the report.
    Empty list means all citations are valid.
    """
    chunk_ids = {c.chunk_id for c in chunk_pool}
    # Bound matches to within a single line — see note in citation_validator_node.
    markers = set(re.findall(r"\[\^([^\]\n]+?)\]", report_md))
    return sorted(markers - chunk_ids)


# ---------------------------------------------------------------------------
# Trace helper
# ---------------------------------------------------------------------------


async def _write_node_event(
    cfg: Any,
    start_ts: float,
    end_ts: float,
    n_markers: int,
    n_unknown: int,
    n_cited: int,
    n_unused: int,
    validation_passed: bool,
) -> None:
    if cfg is None or cfg.trace_writer is None:
        return
    event = NodeEvent(
        run_id=cfg.run_id,
        node_name=_VALIDATOR_ROLE,
        start_ts=start_ts,
        end_ts=end_ts,
        duration_ms=(end_ts - start_ts) * 1000,
        inputs_summary={"n_markers": n_markers, "n_chunks_in_pool": n_cited + n_unused},
        outputs_summary={
            "validation_passed": validation_passed,
            "n_unknown": n_unknown,
            "n_cited": n_cited,
            "n_unused": n_unused,
        },
    )
    try:
        await cfg.trace_writer.write(event)
    except Exception as exc:
        logger.warning("Trace write failed (citation_validator): %s", exc)
