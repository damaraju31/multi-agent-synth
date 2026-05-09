"""Critic agent node — LLM-judge + DeBERTa-MNLI cross-source contradiction check.

Production routing: cfg.client_for("complex") which resolves to
LiteLLMClient(gemini/gemini-2.5-pro) in production, with Anthropic
Sonnet 4.6 available as a swap (--complex-model claude-sonnet-4-6).
In mock-LLM mode falls back to cfg.llm_client.

Pipeline per cluster:
  1. Skip if already pre-flagged by Reconciler (contradicts_input=True).
  2. LLM-judge: FEVER three-way label (SUPPORTED/CONTRADICTED/NEI) via Instructor.
  3. DeBERTa-MNLI cross-source pass: override to CONTRADICTED if contradiction prob > 0.7.
  4. Populate retry_targets with cluster_ids that are CONTRADICTED (only on round 0).

DiskCache key: "critic_judge:v1:{model}:{sha256(canonical_text + "|" + sorted_chunk_ids)}"
Concurrency: asyncio.Semaphore(25) gates per-cluster TaskGroup tasks.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import time
from pathlib import Path
from typing import Any, Literal

from instructor.core import InstructorRetryException
from pydantic import BaseModel, Field

from multi_agent_synth.llm.cost import BudgetExceededError
from multi_agent_synth.nli.mnli import _DEFAULT_CONTRADICTION_THRESHOLD, MNLIRunner
from multi_agent_synth.schemas import Chunk, ClusteredClaim, Verdict
from multi_agent_synth.state import OverallState
from multi_agent_synth.trace.events import NodeEvent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants — no magic strings
# ---------------------------------------------------------------------------

_JUDGE_PROMPT_VERSION = "v1"
_NLI_CONTRADICTION_THRESHOLD: float = _DEFAULT_CONTRADICTION_THRESHOLD  # 0.7
_NLI_MAX_PAIRS_PER_CLUSTER = 6  # cap to keep NLI cost bounded
_JUDGE_ROLE = "critic_judge"


# ---------------------------------------------------------------------------
# Internal Pydantic model for LLM-judge structured output
# ---------------------------------------------------------------------------


class VerdictDraft(BaseModel):
    label: Literal["SUPPORTED", "CONTRADICTED", "NEI"]
    # Bumped from 400 -> 1500: Gemini Flash on complex reasoning (post model
    # tier change) produces longer rationales that consistently exceeded 400.
    # 18 of 219 critic_judge calls in a verification run failed
    # validation at 400 chars. 1500 is comfortably above observed worst case
    # (~600 chars) without inviting essay-length rationales.
    rationale: str = Field(max_length=1500)
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    contradicting_chunk_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

_JUDGE_SYSTEM_PROMPT = """\
You are a fact-verification judge. You receive ONE canonical claim plus the \
source-document chunks that support it. You must label the claim using FEVER \
three-way labels.

Labels:
- SUPPORTED: at least one chunk clearly states or directly entails the claim.
- CONTRADICTED: at least one chunk directly contradicts the claim, OR multiple \
chunks conflict with each other on the claim's substance.
- NEI: not enough information — chunks are too tangential or vague to confirm or deny.

Rules:
1. Decide based ONLY on the chunk text. No outside knowledge.
2. Always identify which chunk_ids you used as evidence.
3. If CONTRADICTED, identify which chunk_ids contradict the claim.
4. Rationale: 1-2 sentences explaining the verdict.\
"""


# ---------------------------------------------------------------------------
# Cache key construction
# ---------------------------------------------------------------------------


def _judge_cache_key(model: str, canonical_text: str, chunk_ids: list[str]) -> str:
    """Stable cache key for a critic judge call.

    Format: "critic_judge:v1:<model>:<sha256(canonical|sorted_ids)>"
    """
    sorted_ids = "|".join(sorted(chunk_ids))
    content_hash = hashlib.sha256(
        f"{canonical_text}|{sorted_ids}".encode()
    ).hexdigest()
    return f"critic_judge:{_JUDGE_PROMPT_VERSION}:{model}:{content_hash}"


# ---------------------------------------------------------------------------
# Per-cluster LLM judge
# ---------------------------------------------------------------------------


async def _judge_cluster(
    cluster: ClusteredClaim,
    chunk_index: dict[str, Chunk],
    cfg: Any,  # RunConfig
) -> Verdict:
    """Judge a single ClusteredClaim. Returns a Verdict.

    Fast-path: if Reconciler pre-flagged contradicts_input=True, skip LLM call.
    Fallback: on LLM error, emit NEI with error rationale.
    """
    cluster_id = cluster.cluster_id

    # --- Fast-path: Reconciler pre-flag ---
    if cluster.meta.get("contradicts_input") is True:
        logger.info(
            "critic: cluster %s pre-flagged by Reconciler as contradicts_input — skipping LLM",
            cluster_id,
        )
        chunk_ids = [ref.chunk_id for ref in cluster.supporting_chunks]
        return Verdict(
            cluster_id=cluster_id,
            label="CONTRADICTED",
            rationale="Reconciler pre-flag: input claims disagreed before merge.",
            evidence_chunk_ids=chunk_ids,
            contradicting_chunk_ids=chunk_ids,
        )

    # --- Build user message with supporting chunks ---
    client = cfg.client_for("complex")
    chunk_ids = [ref.chunk_id for ref in cluster.supporting_chunks]
    chunk_lines: list[str] = []
    for ref in cluster.supporting_chunks:
        chunk = chunk_index.get(ref.chunk_id)
        if chunk is not None:
            chunk_lines.append(
                f"[chunk_id={chunk.chunk_id}] (file={chunk.file_id}, format={chunk.source_format})\n{chunk.text}"
            )
        else:
            chunk_lines.append(
                f"[chunk_id={ref.chunk_id}] (file={ref.file_id}, format={ref.source_format})\n[chunk text unavailable]"
            )

    chunks_block = "\n\n".join(chunk_lines)
    user_content = f"Canonical claim: {cluster.canonical_text}\n\nSupporting chunks:\n{chunks_block}"

    messages = [{"role": "user", "content": user_content}]

    cache_key = _judge_cache_key(client.model, cluster.canonical_text, chunk_ids)

    try:
        result: VerdictDraft = await client.complete(
            messages=messages,
            response_model=VerdictDraft,
            agent_role=_JUDGE_ROLE,
            cache_key=cache_key,
            max_tokens=8192,  # complex tier: Gemini Pro reasoning budget + visible output
            system=_JUDGE_SYSTEM_PROMPT,
        )
        return Verdict(
            cluster_id=cluster_id,
            label=result.label,
            rationale=result.rationale,
            evidence_chunk_ids=result.evidence_chunk_ids,
            contradicting_chunk_ids=result.contradicting_chunk_ids,
        )
    except BudgetExceededError:
        # Budget exceeded is a hard stop; do NOT swallow into a per-cluster fallback
        # or we death-spiral incurring cost on every subsequent cluster's failed call.
        raise
    except (ValueError, RuntimeError, InstructorRetryException) as exc:
        logger.warning(
            "critic: LLM judge failed for cluster %s: %s — emitting NEI fallback",
            cluster_id,
            exc,
        )
        return Verdict(
            cluster_id=cluster_id,
            label="NEI",
            rationale=f"LLM-judge unavailable: {exc}",
            evidence_chunk_ids=chunk_ids,
            contradicting_chunk_ids=[],
        )


# ---------------------------------------------------------------------------
# Main critic node
# ---------------------------------------------------------------------------


async def critic_node(state: OverallState) -> dict[str, Any]:
    """Evaluate every ClusteredClaim → Verdict. May populate retry_targets.

    Step 1: stop-after check.
    Step 2: build chunk lookup.
    Step 3: LLM-judge all clusters concurrently (TaskGroup).
    Step 4: DeBERTa-MNLI cross-source override pass.
    Step 5: populate retry_targets (only on retry_round 0).
    Step 6: trace + snapshot.
    """
    cfg: Any = state.get("_run_config")

    # Step 1 — stop-after check
    from multi_agent_synth.graph import _should_stop_at

    if _should_stop_at(cfg, "critic"):
        logger.info("critic_node: stop_after=%s — skipping critic", getattr(cfg, "stop_after", None))
        return {}

    clusters: list[ClusteredClaim] = list(state.get("clusters", []))
    chunks: list[Chunk] = list(state.get("chunks", []))
    run_id: str = state.get("run_id", "unknown")
    retry_round: int = state.get("retry_round", 0)

    start_ts = time.time()

    if not clusters:
        logger.warning("critic_node: no clusters in state — skipping")
        return {}

    # Step 2 — Build chunk lookup
    chunk_index: dict[str, Chunk] = {c.chunk_id: c for c in chunks}

    # Step 3 — Concurrent LLM-judge via TaskGroup, gated by a semaphore.
    # Gemini 2.5 Pro free tier: 150 requests/min. Anthropic Sonnet: also rate-limited.
    # 10 in-flight = 10 RPS peak = 600 RPM ceiling, but with ~2-5s per LLM call wall
    # time this settles to ~2-5 RPS in practice — comfortably under Gemini's limit.
    verdicts: list[Verdict] = [None] * len(clusters)  # type: ignore[list-item]
    # Semaphore 25: Gemini paid tier 2000 RPM ≫ 25 concurrent. Provides
    # ~70s wall-time win on a representative corpus by reducing serial
    # batches from 42 (422/10) to 17 (422/25).
    sem = asyncio.Semaphore(25)

    async def _gated_judge(cluster: ClusteredClaim) -> Verdict:
        async with sem:
            return await _judge_cluster(cluster, chunk_index, cfg)

    # TaskGroup wraps any raised exception in ExceptionGroup (Py 3.11+).
    # Use except* to unwrap BudgetExceededError so it propagates with its
    # original type — otherwise cli.py's BudgetExceededError handler misses
    # it and the run aborts with an unhelpful unhandled-ExceptionGroup crash.
    try:
        async with asyncio.TaskGroup() as tg:
            task_map = {
                tg.create_task(_gated_judge(cluster)): idx
                for idx, cluster in enumerate(clusters)
            }
    except* BudgetExceededError as eg:
        # Re-raise the first BudgetExceededError unwrapped. Any sibling
        # tasks that also hit the cap are redundant — same root cause.
        # `from None` suppresses the ExceptionGroup chain in tracebacks.
        raise eg.exceptions[0] from None

    for task, idx in task_map.items():
        verdicts[idx] = task.result()

    # Step 4 — DeBERTa-MNLI cross-source contradiction pass
    mnli = MNLIRunner.get()

    # Build eligible clusters: ≥2 supporting chunks from ≥2 distinct file_ids
    nli_eligible: list[int] = []  # indices into verdicts/clusters
    for idx, cluster in enumerate(clusters):
        refs = cluster.supporting_chunks
        if len(refs) < 2:
            continue
        file_ids = {ref.file_id for ref in refs}
        if len(file_ids) < 2:
            continue
        nli_eligible.append(idx)

    nli_overrides = 0

    if nli_eligible and mnli.available:
        # Collect all cross-source pairs across eligible clusters
        # Structure: list of (cluster_idx, chunk_a_id, chunk_b_id, pair_idx_in_all_pairs)
        all_pairs: list[tuple[str, str]] = []
        pair_meta: list[tuple[int, str, str]] = []  # (cluster_idx, chunk_a_id, chunk_b_id)

        for cluster_idx in nli_eligible:
            cluster = clusters[cluster_idx]
            refs = cluster.supporting_chunks

            # Build cross-source pairs only (different file_id)
            cross_pairs: list[tuple[str, str, str, str]] = []  # (a_id, b_id, a_text, b_text)
            for i, ref_a in enumerate(refs):
                for ref_b in refs[i + 1 :]:
                    if ref_a.file_id == ref_b.file_id:
                        continue  # same-source — skip
                    chunk_a = chunk_index.get(ref_a.chunk_id)
                    chunk_b = chunk_index.get(ref_b.chunk_id)
                    if chunk_a is None or chunk_b is None:
                        continue
                    cross_pairs.append(
                        (ref_a.chunk_id, ref_b.chunk_id, chunk_a.text, chunk_b.text)
                    )

            # Cap at _NLI_MAX_PAIRS_PER_CLUSTER
            if len(cross_pairs) > _NLI_MAX_PAIRS_PER_CLUSTER:
                cross_pairs = random.sample(cross_pairs, _NLI_MAX_PAIRS_PER_CLUSTER)

            for a_id, b_id, a_text, b_text in cross_pairs:
                all_pairs.append((a_text, b_text))
                pair_meta.append((cluster_idx, a_id, b_id))

        if all_pairs:
            # One batched find_contradictions call across ALL eligible pairs
            contradiction_hits = mnli.find_contradictions(
                all_pairs, threshold=_NLI_CONTRADICTION_THRESHOLD
            )

            # Group hits by cluster
            cluster_hits: dict[int, list[tuple[str, str, float]]] = {}
            for pair_idx, c_prob in contradiction_hits:
                cluster_idx, a_id, b_id = pair_meta[pair_idx]
                cluster_hits.setdefault(cluster_idx, []).append((a_id, b_id, c_prob))

            for cluster_idx, hits in cluster_hits.items():
                verdict = verdicts[cluster_idx]
                # Override to CONTRADICTED
                existing_contra_ids = list(verdict.contradicting_chunk_ids)
                nli_notes: list[str] = []
                for a_id, b_id, c_prob in hits:
                    if a_id not in existing_contra_ids:
                        existing_contra_ids.append(a_id)
                    if b_id not in existing_contra_ids:
                        existing_contra_ids.append(b_id)
                    nli_notes.append(
                        f"NLI override: contradiction prob={c_prob:.2f} on chunks {a_id} vs {b_id}"
                    )

                nli_suffix = " [" + "; ".join(nli_notes) + "]"
                verdicts[cluster_idx] = Verdict(
                    cluster_id=verdict.cluster_id,
                    label="CONTRADICTED",
                    rationale=verdict.rationale + nli_suffix,
                    evidence_chunk_ids=verdict.evidence_chunk_ids,
                    contradicting_chunk_ids=existing_contra_ids,
                )
                nli_overrides += 1
                logger.info(
                    "critic: NLI override → CONTRADICTED for cluster %s (%d hit(s))",
                    clusters[cluster_idx].cluster_id,
                    len(hits),
                )
    elif nli_eligible and not mnli.available:
        logger.info(
            "NLI pass skipped: model unavailable. LLM-judge verdicts stand for %d eligible clusters.",
            len(nli_eligible),
        )

    # Step 5 — Populate retry_targets (only on first round)
    retry_targets: list[str] = []
    if retry_round < 1:
        retry_targets = [v.cluster_id for v in verdicts if v.label == "CONTRADICTED"]

    end_ts = time.time()

    # Count labels
    label_counts: dict[str, int] = {"SUPPORTED": 0, "CONTRADICTED": 0, "NEI": 0}
    for v in verdicts:
        label_counts[v.label] = label_counts.get(v.label, 0) + 1

    logger.info(
        "critic_node: %d clusters → SUPPORTED=%d, CONTRADICTED=%d, NEI=%d | "
        "NLI overrides=%d | retry_targets=%d",
        len(clusters),
        label_counts["SUPPORTED"],
        label_counts["CONTRADICTED"],
        label_counts["NEI"],
        nli_overrides,
        len(retry_targets),
    )

    # Step 6 — Trace + snapshot
    await _write_node_event(
        cfg=cfg,
        start_ts=start_ts,
        end_ts=end_ts,
        n_clusters=len(clusters),
        nli_eligible=len(nli_eligible),
        n_supported=label_counts["SUPPORTED"],
        n_contradicted=label_counts["CONTRADICTED"],
        n_nei=label_counts["NEI"],
        nli_overrides=nli_overrides,
        retry_targets=len(retry_targets),
    )
    await _snapshot_verdicts(cfg, run_id, verdicts)

    return {
        "verdicts": verdicts,
        "retry_targets": retry_targets,
    }


# ---------------------------------------------------------------------------
# Trace + snapshot helpers
# ---------------------------------------------------------------------------


async def _write_node_event(
    cfg: Any,
    start_ts: float,
    end_ts: float,
    n_clusters: int,
    nli_eligible: int,
    n_supported: int,
    n_contradicted: int,
    n_nei: int,
    nli_overrides: int,
    retry_targets: int,
) -> None:
    """Emit a NodeEvent for the critic to the trace writer."""
    if cfg is None or cfg.trace_writer is None:
        return
    event = NodeEvent(
        run_id=cfg.run_id,
        node_name="critic",
        start_ts=start_ts,
        end_ts=end_ts,
        duration_ms=(end_ts - start_ts) * 1000,
        inputs_summary={"n_clusters": n_clusters, "nli_eligible": nli_eligible},
        outputs_summary={
            "n_supported": n_supported,
            "n_contradicted": n_contradicted,
            "n_nei": n_nei,
            "nli_overrides": nli_overrides,
            "retry_targets": retry_targets,
        },
    )
    try:
        await cfg.trace_writer.write(event)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Trace write failed (critic): %s", exc)


async def _snapshot_verdicts(cfg: Any, run_id: str, verdicts: list[Verdict]) -> None:
    """Write verdicts.jsonl snapshot to data/runs/<run_id>/verdicts.jsonl."""
    if cfg is None:
        return
    try:
        settings = getattr(cfg, "settings", None)
        if settings is not None and hasattr(settings, "runs_dir"):
            run_dir = Path(settings.runs_dir) / run_id
        else:
            run_dir = Path("data/runs") / run_id

        run_dir.mkdir(parents=True, exist_ok=True)
        out_path = run_dir / "verdicts.jsonl"
        with out_path.open("w", encoding="utf-8") as fh:
            for verdict in verdicts:
                fh.write(verdict.model_dump_json() + "\n")
        logger.info("critic_node: wrote %d verdicts to %s", len(verdicts), out_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to write verdicts.jsonl snapshot: %s", exc)
