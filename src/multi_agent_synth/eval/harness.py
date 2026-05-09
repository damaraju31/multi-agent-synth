"""Lightweight eval harness for multi-agent-synth.

Computes three metrics against a golden fact set:

  citation_precision
      Of the chunk_ids cited in report.md (via [^chunk_id] markers),
      what fraction appear in at least one golden fact's expected_chunk_ids?
      This is a generous precision measure: it checks whether the report
      cited something the golden set considers relevant, not whether each
      cited sentence is entailed by its chunk.  The limitation is documented
      in the README.

  citation_recall
      Of the golden facts, what fraction had at least one expected_chunk_id
      appear as a [^chunk_id] marker in the report?

  claim_coverage
      (n_clusters with SUPPORTED verdict) / (n_clusters total).
      A SUPPORTED verdict means the Critic judged the evidence sufficient;
      coverage measures how many clusters made it through to the report.
      In the mock-LLM demo all clusters are SUPPORTED, so coverage=1.0.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class EvalResult:
    citation_precision: float
    citation_recall: float
    claim_coverage: float
    n_facts: int
    n_facts_recalled: int
    n_markers_in_report: int
    n_markers_correct: int
    n_clusters_total: int
    n_clusters_supported: int
    n_unknown_markers: int
    notes: list[str] = field(default_factory=list)


def _parse_markers(report_md: str) -> set[str]:
    """Extract all [^chunk_id] marker values from report markdown."""
    # Matches [^anything] but not footnote definitions like [^id]: ...
    pattern = re.compile(r"\[\^([^\]]+)\](?!:)")
    return set(pattern.findall(report_md))


def evaluate(run_dir: Path, golden_yaml: Path) -> EvalResult:
    """Evaluate a completed pipeline run against a golden fact set.

    Parameters
    ----------
    run_dir:
        Path to the run directory (e.g. data/runs/demo).
    golden_yaml:
        Path to the golden YAML file (e.g. data/eval/golden.yaml).

    Returns
    -------
    EvalResult with computed metrics and explanatory notes.
    """
    notes: list[str] = []

    # --- Load report.md ---
    report_path = run_dir / "report.md"
    if not report_path.exists():
        raise FileNotFoundError(f"report.md not found in {run_dir}")
    report_md = report_path.read_text(encoding="utf-8")
    markers_in_report = _parse_markers(report_md)

    # --- Load chunks.jsonl (for pool size) ---
    chunks_path = run_dir / "chunks.jsonl"
    n_chunks_in_pool = 0
    if chunks_path.exists():
        with chunks_path.open(encoding="utf-8") as fh:
            n_chunks_in_pool = sum(1 for _ in fh)

    # --- Load clusters.jsonl ---
    clusters_path = run_dir / "clusters.jsonl"
    n_clusters_total = 0
    if clusters_path.exists():
        with clusters_path.open(encoding="utf-8") as fh:
            n_clusters_total = sum(1 for _ in fh)

    # --- Load verdicts.jsonl ---
    verdicts_path = run_dir / "verdicts.jsonl"
    n_clusters_supported = 0
    if verdicts_path.exists():
        with verdicts_path.open(encoding="utf-8") as fh:
            for line in fh:
                v: dict[str, Any] = json.loads(line)
                if v.get("label") == "SUPPORTED":
                    n_clusters_supported += 1

    # --- Load citation_audit.json ---
    n_unknown_markers = 0
    audit_path = run_dir / "citation_audit.json"
    if audit_path.exists():
        audit: dict[str, Any] = json.loads(audit_path.read_text(encoding="utf-8"))
        n_unknown_markers = audit.get("n_unknown", 0)
        if n_unknown_markers > 0:
            notes.append(
                f"citation_audit reports {n_unknown_markers} unknown markers — "
                "precision figures may be inflated."
            )

    # --- Load golden facts ---
    with golden_yaml.open(encoding="utf-8") as fh:
        golden: dict[str, Any] = yaml.safe_load(fh)
    facts: list[dict[str, Any]] = golden.get("facts", [])
    n_facts = len(facts)

    # Build the union of all expected_chunk_ids across all golden facts
    all_golden_chunk_ids: set[str] = set()
    for fact in facts:
        for cid in fact.get("expected_chunk_ids", []):
            all_golden_chunk_ids.add(cid)

    # --- Citation recall: per-fact check ---
    n_facts_recalled = 0
    for fact in facts:
        expected = set(fact.get("expected_chunk_ids", []))
        if expected & markers_in_report:
            n_facts_recalled += 1

    # --- Citation precision: per-marker check ---
    n_markers_correct = 0
    for marker in markers_in_report:
        if marker in all_golden_chunk_ids:
            n_markers_correct += 1

    n_markers = len(markers_in_report)
    citation_precision = n_markers_correct / n_markers if n_markers > 0 else 0.0
    citation_recall = n_facts_recalled / n_facts if n_facts > 0 else 0.0

    # --- Claim coverage ---
    claim_coverage = (
        n_clusters_supported / n_clusters_total if n_clusters_total > 0 else 0.0
    )

    # --- Notes ---
    if n_markers == 0:
        notes.append(
            "No [^chunk_id] markers found in report.md — "
            "run the full pipeline (not --stop-after) to populate the report."
        )
    if n_chunks_in_pool > 0 and n_markers < 5:  # noqa: PLR2004
        notes.append(
            f"Only {n_markers} markers in a {n_chunks_in_pool}-chunk corpus — "
            "mock-LLM run cites 2 fixed chunks; live run produces substantive citations."
        )

    return EvalResult(
        citation_precision=citation_precision,
        citation_recall=citation_recall,
        claim_coverage=claim_coverage,
        n_facts=n_facts,
        n_facts_recalled=n_facts_recalled,
        n_markers_in_report=n_markers,
        n_markers_correct=n_markers_correct,
        n_clusters_total=n_clusters_total,
        n_clusters_supported=n_clusters_supported,
        n_unknown_markers=n_unknown_markers,
        notes=notes,
    )
