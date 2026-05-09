"""Tests for the eval harness (Block G).

Three test scenarios:
  1. Perfect precision and recall — all facts cited, all markers in golden set.
  2. Partial recall — only 3 of 5 facts cited.
  3. n_unknown_markers=0 is required for citation_audit sanity.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest
import yaml


@pytest.fixture()
def tmp_run(tmp_path: Path) -> Path:
    """Return a path to a temporary run directory."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    return run_dir


def _write_run(
    run_dir: Path,
    report_md: str,
    n_chunks: int = 10,
    n_clusters: int = 3,
    n_supported: int = 3,
    n_unknown: int = 0,
) -> None:
    """Populate a minimal run directory for eval testing."""
    (run_dir / "report.md").write_text(report_md, encoding="utf-8")

    with (run_dir / "chunks.jsonl").open("w", encoding="utf-8") as fh:
        for i in range(n_chunks):
            fh.write(json.dumps({"chunk_id": f"T{i}", "text": f"chunk {i}"}) + "\n")

    with (run_dir / "clusters.jsonl").open("w", encoding="utf-8") as fh:
        for i in range(n_clusters):
            fh.write(json.dumps({"cluster_id": f"cl_{i}"}) + "\n")

    with (run_dir / "verdicts.jsonl").open("w", encoding="utf-8") as fh:
        for i in range(n_clusters):
            label = "SUPPORTED" if i < n_supported else "NEI"
            fh.write(json.dumps({"cluster_id": f"cl_{i}", "label": label}) + "\n")

    (run_dir / "citation_audit.json").write_text(
        json.dumps(
            {
                "validation_passed": n_unknown == 0,
                "n_markers": report_md.count("[^"),
                "n_unknown": n_unknown,
                "unknown_markers": [],
            }
        ),
        encoding="utf-8",
    )


def _write_golden(tmp_path: Path, facts: list[dict]) -> Path:
    golden_path = tmp_path / "golden.yaml"
    golden_path.write_text(yaml.dump({"facts": facts}), encoding="utf-8")
    return golden_path


# ---------------------------------------------------------------------------
# Test 1: perfect precision, perfect recall
# ---------------------------------------------------------------------------


def test_eval_perfect_recall_perfect_precision(tmp_path: Path, tmp_run: Path) -> None:
    """All 3 facts cited, all 2 markers are in the golden set → precision=1.0, recall=1.0."""
    report = textwrap.dedent("""\
        ## Summary

        The sensor crashed on 2024-07-19. [^chunk_A]
        The update was rolled back. [^chunk_B]

        ## References

        [^chunk_A]: Evidence A
        [^chunk_B]: Evidence B
    """)
    _write_run(tmp_run, report, n_chunks=5, n_clusters=3, n_supported=3)

    facts = [
        {"id": "F1", "text": "Sensor crashed.", "expected_chunk_ids": ["chunk_A"]},
        {"id": "F2", "text": "Update was rolled back.", "expected_chunk_ids": ["chunk_B"]},
        {"id": "F3", "text": "Both events happened.", "expected_chunk_ids": ["chunk_A", "chunk_B"]},
    ]
    golden_path = _write_golden(tmp_path, facts)

    from multi_agent_synth.eval.harness import evaluate

    result = evaluate(tmp_run, golden_path)

    assert result.citation_precision == pytest.approx(1.0)
    assert result.citation_recall == pytest.approx(1.0)
    assert result.n_facts_recalled == 3
    assert result.n_markers_in_report == 2
    assert result.n_markers_correct == 2


# ---------------------------------------------------------------------------
# Test 2: partial recall
# ---------------------------------------------------------------------------


def test_eval_partial_recall(tmp_path: Path, tmp_run: Path) -> None:
    """5 facts, report cites only chunks for 3 of them → recall = 0.6."""
    report = textwrap.dedent("""\
        ## Summary

        Fact A is supported. [^c1]
        Fact C is supported. [^c3]
        Fact E is supported. [^c5]

        ## References

        [^c1]: Source 1
        [^c3]: Source 3
        [^c5]: Source 5
    """)
    _write_run(tmp_run, report, n_chunks=10, n_clusters=5, n_supported=5)

    facts = [
        {"id": "F1", "text": "Fact A.", "expected_chunk_ids": ["c1"]},
        {"id": "F2", "text": "Fact B.", "expected_chunk_ids": ["c2"]},
        {"id": "F3", "text": "Fact C.", "expected_chunk_ids": ["c3"]},
        {"id": "F4", "text": "Fact D.", "expected_chunk_ids": ["c4"]},
        {"id": "F5", "text": "Fact E.", "expected_chunk_ids": ["c5"]},
    ]
    golden_path = _write_golden(tmp_path, facts)

    from multi_agent_synth.eval.harness import evaluate

    result = evaluate(tmp_run, golden_path)

    assert result.citation_recall == pytest.approx(0.6)
    assert result.n_facts_recalled == 3
    assert result.n_facts == 5


# ---------------------------------------------------------------------------
# Test 3: n_unknown_markers=0 is surface in EvalResult and notes
# ---------------------------------------------------------------------------


def test_eval_no_unknown_markers_clean(tmp_path: Path, tmp_run: Path) -> None:
    """When citation_audit.json reports n_unknown=0, EvalResult.n_unknown_markers is 0
    and no contamination warning is added to notes."""
    report = "## Summary\n\nFact. [^c1]\n\n## References\n\n[^c1]: Source\n"
    _write_run(tmp_run, report, n_unknown=0)

    facts = [{"id": "F1", "text": "Fact.", "expected_chunk_ids": ["c1"]}]
    golden_path = _write_golden(tmp_path, facts)

    from multi_agent_synth.eval.harness import evaluate

    result = evaluate(tmp_run, golden_path)

    assert result.n_unknown_markers == 0
    contamination_notes = [n for n in result.notes if "unknown" in n.lower()]
    assert contamination_notes == [], (
        "No contamination warning expected when n_unknown=0"
    )


def test_eval_unknown_markers_adds_note(tmp_path: Path, tmp_run: Path) -> None:
    """When citation_audit.json reports n_unknown>0, EvalResult notes it."""
    report = "## Summary\n\nFact. [^c1]\n\n## References\n\n[^c1]: Source\n"
    _write_run(tmp_run, report, n_unknown=3)

    facts = [{"id": "F1", "text": "Fact.", "expected_chunk_ids": ["c1"]}]
    golden_path = _write_golden(tmp_path, facts)

    from multi_agent_synth.eval.harness import evaluate

    result = evaluate(tmp_run, golden_path)

    assert result.n_unknown_markers == 3
    assert any("3 unknown markers" in n for n in result.notes)
