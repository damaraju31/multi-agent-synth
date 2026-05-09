"""LangGraph state schema for the multi-agent-synth pipeline.

Reducer semantics — three patterns are in use:

  FAN-IN (operator.add): each upstream Send emits a *partial* contribution;
    the reducer accumulates them all. Use for fields populated by the
    researcher fan-out (chunks, claims) where every parallel invocation
    appends its slice.

  SNAPSHOT (_last_write_wins): the emitting node produces the *complete*
    current list every time it fires. Use for retry_targets and sections
    where there's no concept of identity-based merging.

  MERGE-BY-ID (_merge_by_id_*): the emitting node produces a complete list
    keyed by an id field. New entries replace old entries with the same id;
    old entries that aren't in the new emission are kept. Used for clusters
    and verdicts on the bounded-retry cycle: pass-2 reconciler/critic only
    operate on NEW (retry-round) claims/clusters but state should retain
    pass-1's still-valid entries for stable cluster_ids.

The reducer choices below are load-bearing: an earlier `operator.add`
default on the `clusters` and `verdicts` snapshot fields caused
double-accumulation across the bounded-retry cycle (state ended up with
both pass-1 and pass-2 entries, with conflicting verdicts for the same
cluster_id). The current reducers preserve pass-1 results while letting
the retry round emit only newly-resolved entries.
"""

import operator
from typing import Annotated, Any

from typing_extensions import TypedDict

from multi_agent_synth.schemas import Chunk, Claim, ClusteredClaim, SectionRender, Verdict


def _last_write_wins(_old: list, new: list) -> list:
    """Reducer: replace state value with the new return rather than concatenating."""
    return new


def _merge_by_cluster_id(
    old: list[ClusteredClaim],
    new: list[ClusteredClaim],
) -> list[ClusteredClaim]:
    """Reducer: merge two cluster lists by cluster_id; new entries win on collision.

    On the bounded-retry cycle the second reconciler pass returns ONLY the new
    clusters from the retry-round claims. Without this reducer (under
    _last_write_wins), state's pass-1 clusters would be wiped — and with them
    the still-valid pass-1 verdicts that the synthesizer needs to render
    sections. With this reducer, pass-1 entries survive and pass-2 entries
    update by id when a cluster_id collision occurs (rare, since reconciler
    generates fresh uuid-based ids).
    """
    if not old:
        return list(new)
    by_id: dict[str, ClusteredClaim] = {c.cluster_id: c for c in old}
    for c in new:
        by_id[c.cluster_id] = c
    return list(by_id.values())


def _merge_by_verdict_id(
    old: list[Verdict],
    new: list[Verdict],
) -> list[Verdict]:
    """Reducer: merge verdict lists by cluster_id; new entries win on collision.

    Same reasoning as _merge_by_cluster_id: on the retry cycle, critic pass 2
    operates only on the new clusters but state should retain pass-1's
    SUPPORTED/NEI verdicts that don't need re-judgment. The cluster_id ↔ verdict
    relationship is 1:1, so cluster_id is the natural merge key.
    """
    if not old:
        return list(new)
    by_id: dict[str, Verdict] = {v.cluster_id: v for v in old}
    for v in new:
        by_id[v.cluster_id] = v
    return list(by_id.values())


class OverallState(TypedDict, total=False):
    """Top-level pipeline state passed through every LangGraph node.

    Uses total=False so private fields (_run_config, _chunks_path) are optional.

    Fan-in fields (operator.add) — each Send emission is a partial contribution:
      chunks, claims

    Snapshot fields (_last_write_wins) — node emits the complete list each pass:
      clusters, verdicts, retry_targets, sections

    Private fields (prefixed _) carry non-serializable runtime references:
      _run_config: RunConfig dataclass, threaded via initial state + Send payloads.
      _chunks_path: Optional Path override for chunks.jsonl location.
    """

    # Fan-in: researcher fan-out appends partial slices; reducer accumulates.
    chunks: Annotated[list[Chunk], operator.add]
    claims: Annotated[list[Claim], operator.add]
    # Merge-by-id: the bounded-retry round emits only the new entries from
    # the retry round; state retains pass-1 entries for stable cluster_ids
    # that don't need re-clustering or re-judgment.
    clusters: Annotated[list[ClusteredClaim], _merge_by_cluster_id]
    verdicts: Annotated[list[Verdict], _merge_by_verdict_id]
    # Snapshot: bounded_retry clears via {"retry_targets": []}. operator.add
    # would make that a no-op (empty list concatenated with existing list).
    retry_targets: Annotated[list[str], _last_write_wins]
    # Snapshot: synthesizer_render emits the full section list once.
    sections: Annotated[list[SectionRender], _last_write_wins]
    report_md: str | None
    run_id: str
    # retry_round tracks bounded-retry rounds. Uses replacement semantics (lambda
    # _, new: new) — nodes always return the new integer value. Simpler than an
    # Annotated reducer because int fields can't use operator.add safely here.
    retry_round: int
    # Private runtime fields — not checkpointed (MemorySaver only, in-process)
    _run_config: Any  # RunConfig instance
    _chunks_path: str | None  # Optional override for chunks.jsonl path
    _outline: Any  # ReportOutline produced by synthesizer_outline_node (Block F)
    _audit_path: str | None  # Optional override for citation_audit.json path
