"""Reconciler agent node — clusters Claims and merges each cluster.

Pipeline:
  1. Embed all claims with sentence-transformers/all-MiniLM-L6-v2 (lazy singleton).
  2. Agglomerative cosine clustering (sklearn >=1.4, metric='cosine' NOT affinity=).
  3. LLM-merge each multi-member cluster; single-member clusters pass through.
  4. Snapshot clusters to data/runs/<run_id>/clusters.jsonl for Block E isolation.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from typing import Any

from instructor.core import InstructorRetryException
from pydantic import BaseModel, Field

from multi_agent_synth.llm.cost import BudgetExceededError
from multi_agent_synth.schemas import Chunk, ChunkRef, Claim, ClusteredClaim
from multi_agent_synth.state import OverallState
from multi_agent_synth.trace.events import NodeEvent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants — no magic strings
# ---------------------------------------------------------------------------

_EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
_EMBED_BATCH_SIZE = 64
# Cosine-distance threshold for AgglomerativeClustering. Two claims merge into
# the same cluster when their cosine distance is < threshold (i.e., cosine
# similarity > 1 - threshold).
#
# 0.45 threshold: chosen via offline simulation on the corpus's
# canonical_texts at thresholds 0.35-0.55. 0.35 was the prior value;
# 0.45 yields ~26-30% fewer clusters on the same input (verified live in
# the post-retry corpus subset). Fewer clusters = fewer Critic LLM judgments.
# Risk: over-merging distinct facts. Mitigation: the Critic's NLI cross-source
# pass still flags contradictions, and the ClusteredClaim.canonical_text
# generation still preserves all member-claim citations.
_CLUSTER_DISTANCE_THRESHOLD = 0.45
_CLUSTER_LINKAGE = "average"
_MERGE_PROMPT_VERSION = "v1"
_CLUSTER_ID_PREFIX = "cl_"
_MERGE_METHOD_PASSTHROUGH = "passthrough"
_MERGE_METHOD_LLM = "llm"
_MERGE_METHOD_FALLBACK = "fallback_first_member"

# ---------------------------------------------------------------------------
# Embedding model singleton — lazy-loaded on first call.
# Load cost is ~3s; a fan-in node runs once per pipeline run, but the test
# suite calls it many times. Singleton keeps the cost to once per process.
# ---------------------------------------------------------------------------

_MODEL: Any = None  # SentenceTransformer | None


def _get_embedding_model() -> Any:
    """Return the SentenceTransformer singleton, constructing it on first call."""
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    from sentence_transformers import SentenceTransformer  # type: ignore[import]

    logger.info("Loading embedding model: %s", _EMBEDDING_MODEL_NAME)
    _MODEL = SentenceTransformer(_EMBEDDING_MODEL_NAME)
    return _MODEL


# ---------------------------------------------------------------------------
# Internal Pydantic model for LLM-merge structured output
# ---------------------------------------------------------------------------


class MergedClaimDraft(BaseModel):
    canonical_text: str = Field(
        description=(
            "Single canonical statement representing all input claims; "
            "max 30 words; present tense; no source pronouns."
        )
    )
    contradicts_input: bool = Field(
        default=False,
        description=(
            "True if the input claims contradict each other and a single "
            "canonical statement misrepresents the dispute."
        ),
    )


# ---------------------------------------------------------------------------
# Merge system prompt
# ---------------------------------------------------------------------------

_MERGE_SYSTEM_PROMPT = """\
You are a fact-aggregator merging multiple claims that semantic similarity says are about \
the same fact. Produce a single canonical statement representing them all. Rules:
1. Stay neutral on contested phrasings — pick the most specific factual core.
2. If the input claims actually contradict (not paraphrase), set contradicts_input=true \
and emit a deliberately-vague canonical that the downstream Critic can flag.
3. No citations, no source attributions in the canonical text.
4. Max 30 words. Present tense. Self-contained.\
"""


# ---------------------------------------------------------------------------
# Cache key construction — mirrors Block C's make_cache_key pattern
# ---------------------------------------------------------------------------


def _merge_cache_key(model: str, claim_texts: list[str]) -> str:
    """Stable cache key for a merge call.

    Format: "reconciler_merge:<version>:<model>:<sha256(sorted_texts)>"
    Sorting ensures the key is order-independent (same cluster, different iteration order).
    """
    sorted_joined = "\n".join(sorted(claim_texts))
    content_hash = hashlib.sha256(sorted_joined.encode("utf-8")).hexdigest()
    return f"reconciler_merge:{_MERGE_PROMPT_VERSION}:{model}:{content_hash}"


# ---------------------------------------------------------------------------
# Cluster merge — one per multi-member cluster, run concurrently
# ---------------------------------------------------------------------------


async def _merge_cluster(
    cluster_id: str,
    claims: list[Claim],
    cfg: Any,  # RunConfig — runtime import avoids circular dep
    chunk_index: dict[str, Chunk],
) -> ClusteredClaim:
    """LLM-merge a multi-member cluster into a canonical ClusteredClaim.

    Falls back to first-member text if the LLM call raises.
    """
    client = cfg.client_for("simple")
    claim_texts = [c.text for c in claims]
    cache_key = _merge_cache_key(client.model, claim_texts)

    user_lines = "\n".join(f"- {t}" for t in claim_texts)
    messages = [
        {"role": "user", "content": f"Cluster of claims to merge:\n{user_lines}"},
    ]

    supporting_chunks = _build_supporting_chunks(claims, chunk_index)
    member_claim_ids = [c.claim_id for c in claims]

    merge_method = _MERGE_METHOD_LLM
    try:
        result: MergedClaimDraft = await client.complete(
            messages=messages,
            response_model=MergedClaimDraft,
            agent_role="reconciler_merge",
            cache_key=cache_key,
            max_tokens=2048,  # simple tier: Gemini Flash reasoning budget + visible output
            system=_MERGE_SYSTEM_PROMPT,
        )
        canonical_text = result.canonical_text
        meta: dict[str, Any] = {
            "merge_method": merge_method,
            "n_members": len(claims),
            "contradicts_input": result.contradicts_input,
            "model": client.model,
        }
    except BudgetExceededError:
        # Budget cap is a hard halt; do NOT swallow into a per-cluster fallback.
        raise
    except (ValueError, RuntimeError, InstructorRetryException) as exc:
        logger.warning(
            "LLM merge failed for cluster %s (%d claims): %s — falling back to first member",
            cluster_id,
            len(claims),
            exc,
        )
        canonical_text = claims[0].text
        merge_method = _MERGE_METHOD_FALLBACK
        meta = {
            "merge_method": merge_method,
            "n_members": len(claims),
            "contradicts_input": False,
            "model": getattr(client, "model", "unknown"),
            "fallback_reason": str(exc),
        }

    return ClusteredClaim(
        cluster_id=cluster_id,
        canonical_text=canonical_text,
        supporting_chunks=supporting_chunks,
        member_claim_ids=member_claim_ids,
        meta=meta,
    )


def _build_supporting_chunks(claims: list[Claim], chunk_index: dict[str, Chunk]) -> list[ChunkRef]:
    """Build deduplicated list of ChunkRefs from all member claims.

    Deduplication is by chunk_id — citations widen, never narrow.
    """
    seen: set[str] = set()
    refs: list[ChunkRef] = []
    for claim in claims:
        cid = claim.source_chunk_id
        if cid in seen:
            continue
        seen.add(cid)
        chunk = chunk_index.get(cid)
        if chunk is not None:
            refs.append(
                ChunkRef(
                    chunk_id=chunk.chunk_id,
                    file_id=chunk.file_id,
                    source_format=chunk.source_format,
                )
            )
        else:
            # Chunk metadata unavailable — construct a minimal ref from the claim
            logger.warning(
                "chunk_index missing chunk_id=%s (claim=%s); ChunkRef will lack file metadata",
                cid,
                claim.claim_id,
            )
            refs.append(
                ChunkRef(
                    chunk_id=cid,
                    file_id=claim.meta.get("file_id", "unknown"),
                    source_format=claim.meta.get("source_format", "pdf"),  # type: ignore[arg-type]
                )
            )
    return refs


# ---------------------------------------------------------------------------
# Main reconciler node
# ---------------------------------------------------------------------------


async def reconciler_node(state: OverallState) -> dict[str, Any]:
    """Cluster Claims via embeddings → agglomerative cosine → LLM-merge per cluster.

    Reads state["claims"] and state["_run_config"] (RunConfig).
    Returns {"clusters": [list of ClusteredClaim]}.
    """

    cfg: Any = state.get("_run_config")  # type: ignore[arg-type]

    # Step 1 — stop-after check
    from multi_agent_synth.graph import _should_stop_at

    if _should_stop_at(cfg, "reconciler"):
        logger.info("reconciler_node: stop_after=%s — skipping reconciler", cfg.stop_after)
        return {}

    all_claims: list[Claim] = list(state.get("claims", []))
    chunks: list[Chunk] = list(state.get("chunks", []))
    run_id: str = state.get("run_id", "unknown")

    # Block E: idempotency on retry. Build set of claim_ids already clustered.
    # On a retry round, state["clusters"] already contains clusters from round 0.
    # We only embed/cluster NEW claims whose claim_id is not already in any cluster.
    already_clustered_ids: set[str] = set()
    for existing_cluster in state.get("clusters", []):
        for cid in existing_cluster.member_claim_ids:
            already_clustered_ids.add(cid)

    if already_clustered_ids:
        claims = [c for c in all_claims if c.claim_id not in already_clustered_ids]
        logger.info(
            "reconciler_node: %d claims total, %d already clustered → processing %d new claims",
            len(all_claims),
            len(already_clustered_ids),
            len(claims),
        )
    else:
        claims = all_claims

    # Build chunk_id → Chunk index once (used for ChunkRef construction)
    chunk_index: dict[str, Chunk] = {c.chunk_id: c for c in chunks}

    start_ts = time.time()

    # Step 2 — early exits
    if len(claims) == 0:
        logger.warning("reconciler_node: no claims in state — skipping clustering")
        return {}

    if len(claims) == 1:
        logger.info("reconciler_node: single claim — emitting single-member cluster")
        claim = claims[0]
        cluster = ClusteredClaim(
            cluster_id=f"{_CLUSTER_ID_PREFIX}{uuid.uuid4().hex[:8]}",
            canonical_text=claim.text,
            supporting_chunks=_build_supporting_chunks([claim], chunk_index),
            member_claim_ids=[claim.claim_id],
            meta={"merge_method": _MERGE_METHOD_PASSTHROUGH},
        )
        end_ts = time.time()
        await _write_node_event(cfg, start_ts, end_ts, n_claims=1, n_clusters=1, n_multi=0, n_single=1, merge_calls=0)
        await _snapshot_clusters(cfg, run_id, [cluster])
        return {"clusters": [cluster]}

    # Step 3 — embed all claims
    logger.info("reconciler_node: embedding %d claims", len(claims))
    texts = [c.text for c in claims]
    model = _get_embedding_model()

    # Run CPU-bound encode in a thread so we don't block the event loop
    embeddings = await asyncio.to_thread(
        model.encode,
        texts,
        batch_size=_EMBED_BATCH_SIZE,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    )

    # Step 4 — agglomerative clustering
    # metric="cosine" (NOT affinity= — that param was renamed in sklearn 1.4 and raises TypeError)
    from sklearn.cluster import AgglomerativeClustering  # type: ignore[import]

    clusterer = AgglomerativeClustering(
        n_clusters=None,
        metric="cosine",
        linkage=_CLUSTER_LINKAGE,
        distance_threshold=_CLUSTER_DISTANCE_THRESHOLD,
    )
    labels = await asyncio.to_thread(clusterer.fit_predict, embeddings)

    # Group claims by label
    label_to_claims: dict[int, list[Claim]] = {}
    for label, claim in zip(labels, claims, strict=False):
        label_to_claims.setdefault(int(label), []).append(claim)

    # Step 5 — build ClusteredClaims concurrently
    single_clusters: list[ClusteredClaim] = []
    multi_tasks_args: list[tuple[str, list[Claim]]] = []

    for group_claims in label_to_claims.values():
        cluster_id = f"{_CLUSTER_ID_PREFIX}{uuid.uuid4().hex[:8]}"
        if len(group_claims) == 1:
            claim = group_claims[0]
            single_clusters.append(
                ClusteredClaim(
                    cluster_id=cluster_id,
                    canonical_text=claim.text,
                    supporting_chunks=_build_supporting_chunks([claim], chunk_index),
                    member_claim_ids=[claim.claim_id],
                    meta={"merge_method": _MERGE_METHOD_PASSTHROUGH},
                )
            )
        else:
            multi_tasks_args.append((cluster_id, group_claims))

    # Concurrent LLM merges via TaskGroup (Python 3.12), gated by a semaphore
    # to respect provider rate limits (Gemini free tier: 150 RPM).
    merged_clusters: list[ClusteredClaim] = []
    if multi_tasks_args:
        merge_results: list[ClusteredClaim | BaseException] = [None] * len(multi_tasks_args)  # type: ignore[list-item]
        sem = asyncio.Semaphore(10)

        async def _gated_merge(cid: str, group: list[Claim]) -> ClusteredClaim:
            async with sem:
                return await _merge_cluster(cid, group, cfg, chunk_index)

        # TaskGroup wraps any raised exception in ExceptionGroup (Py 3.11+).
        # Use except* to unwrap BudgetExceededError so cli.py's handler can
        # match it by type. Without this, an over-budget run inside the merge
        # fan-out becomes an unhandled ExceptionGroup crash.
        try:
            async with asyncio.TaskGroup() as tg:
                task_map = {
                    tg.create_task(_gated_merge(cluster_id, group_claims)): idx
                    for idx, (cluster_id, group_claims) in enumerate(multi_tasks_args)
                }
        except* BudgetExceededError as eg:
            raise eg.exceptions[0] from None

        for task, idx in task_map.items():
            merge_results[idx] = task.result()

        merged_clusters = [r for r in merge_results if isinstance(r, ClusteredClaim)]

    all_clusters = single_clusters + merged_clusters
    n_multi = len(merged_clusters)
    n_single = len(single_clusters)
    n_total = len(all_clusters)
    merge_calls = len(multi_tasks_args)

    end_ts = time.time()

    logger.info(
        "reconciler_node: %d claims → %d clusters (%d multi-member, %d single-member)",
        len(claims),
        n_total,
        n_multi,
        n_single,
    )

    # Step 6 — trace + snapshot
    await _write_node_event(
        cfg, start_ts, end_ts,
        n_claims=len(claims),
        n_clusters=n_total,
        n_multi=n_multi,
        n_single=n_single,
        merge_calls=merge_calls,
    )
    await _snapshot_clusters(cfg, run_id, all_clusters)

    return {"clusters": all_clusters}


# ---------------------------------------------------------------------------
# Trace + snapshot helpers
# ---------------------------------------------------------------------------


async def _write_node_event(
    cfg: Any,
    start_ts: float,
    end_ts: float,
    n_claims: int,
    n_clusters: int,
    n_multi: int,
    n_single: int,
    merge_calls: int,
) -> None:
    """Emit a NodeEvent for the reconciler to the trace writer."""
    if cfg is None or cfg.trace_writer is None:
        return
    event = NodeEvent(
        run_id=cfg.run_id,
        node_name="reconciler",
        start_ts=start_ts,
        end_ts=end_ts,
        duration_ms=(end_ts - start_ts) * 1000,
        inputs_summary={"n_claims": n_claims},
        outputs_summary={
            "n_clusters": n_clusters,
            "n_multi_member": n_multi,
            "n_single": n_single,
            "merge_calls": merge_calls,
        },
    )
    try:
        await cfg.trace_writer.write(event)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Trace write failed (reconciler): %s", exc)


async def _snapshot_clusters(cfg: Any, run_id: str, clusters: list[ClusteredClaim]) -> None:
    """Write clusters.jsonl snapshot for Block E isolation testing."""
    from pathlib import Path

    if cfg is None:
        return
    try:
        settings = getattr(cfg, "settings", None)
        if settings is not None and hasattr(settings, "runs_dir"):
            run_dir = Path(settings.runs_dir) / run_id
        else:
            run_dir = Path("data/runs") / run_id

        run_dir.mkdir(parents=True, exist_ok=True)
        out_path = run_dir / "clusters.jsonl"
        with out_path.open("w", encoding="utf-8") as fh:
            for cluster in clusters:
                fh.write(cluster.model_dump_json() + "\n")
        logger.info("reconciler_node: wrote %d clusters to %s", len(clusters), out_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to write clusters.jsonl snapshot: %s", exc)
