"""Tests for state reducer semantics.

Verifies that snapshot-shaped fields use _last_write_wins (replacement) and
fan-in fields keep operator.add (accumulation).

LangGraph applies reducers as:  state[key] = reducer(state[key], update[key])
so unit tests can exercise reducers directly.
"""

from __future__ import annotations

from typing import get_args, get_type_hints

from multi_agent_synth.state import OverallState, _last_write_wins

# ---------------------------------------------------------------------------
# Direct reducer unit tests
# ---------------------------------------------------------------------------


def test_last_write_wins_replaces_old_value() -> None:
    """_last_write_wins must return the new list, discarding the old."""
    assert _last_write_wins([1, 2, 3], [4, 5]) == [4, 5]


def test_last_write_wins_with_empty_new_clears_state() -> None:
    """Passing an empty list must clear the field — the bounded_retry clear pattern."""
    assert _last_write_wins([1, 2, 3], []) == []


def test_last_write_wins_with_empty_old() -> None:
    """Works correctly when the old value is empty."""
    assert _last_write_wins([], [7, 8, 9]) == [7, 8, 9]


# ---------------------------------------------------------------------------
# Verify reducer assignments via annotation introspection
# ---------------------------------------------------------------------------


def _get_reducer(field_name: str) -> object:
    """Extract the reducer callable from an OverallState field annotation."""
    hints = get_type_hints(OverallState, include_extras=True)
    annotated = hints[field_name]
    args = get_args(annotated)
    # args[0] is the base type, args[1] is the reducer
    return args[1]


def test_snapshot_fields_use_last_write_wins() -> None:
    """retry_targets and sections use _last_write_wins (no id-based merge)."""
    for field in ("retry_targets", "sections"):
        reducer = _get_reducer(field)
        assert reducer is _last_write_wins, (
            f"Field '{field}' should use _last_write_wins but got {reducer!r}"
        )


def test_clusters_uses_merge_by_cluster_id() -> None:
    """clusters uses _merge_by_cluster_id so pass-1 entries survive a retry."""
    from multi_agent_synth.state import _merge_by_cluster_id

    assert _get_reducer("clusters") is _merge_by_cluster_id


def test_verdicts_uses_merge_by_verdict_id() -> None:
    """verdicts uses _merge_by_verdict_id so stable pass-1 SUPPORTED
    verdicts survive a retry round."""
    from multi_agent_synth.state import _merge_by_verdict_id

    assert _get_reducer("verdicts") is _merge_by_verdict_id


def test_fan_in_fields_use_operator_add() -> None:
    """chunks and claims must keep operator.add (fan-in from researcher Send)."""
    import operator

    for field in ("chunks", "claims"):
        reducer = _get_reducer(field)
        assert reducer is operator.add, (
            f"Field '{field}' should use operator.add but got {reducer!r}"
        )


# ---------------------------------------------------------------------------
# Semantics tests: simulate LangGraph reducer application
# ---------------------------------------------------------------------------


def _apply_reducer(field_name: str, current: list, update: list) -> list:
    """Simulate LangGraph applying the reducer: state[key] = reducer(state[key], update[key])."""
    reducer = _get_reducer(field_name)
    return reducer(current, update)  # type: ignore[operator]


def test_state_reducer_for_clusters_merges_by_id() -> None:
    """Simulates the bounded-retry cycle. Pass-1 clusters survive; pass-2's new
    clusters are added; on cluster_id collision, pass-2 wins.
    """
    from multi_agent_synth.schemas import ClusteredClaim

    pass1 = [
        ClusteredClaim(cluster_id="cl_a", canonical_text="A"),
        ClusteredClaim(cluster_id="cl_b", canonical_text="B"),
    ]
    # Pass 2 emits ONLY the new clusters (idempotency check filters out cl_a, cl_b).
    pass2_new = [
        ClusteredClaim(cluster_id="cl_c", canonical_text="C"),
    ]

    state_after_first = _apply_reducer("clusters", [], pass1)
    state_after_second = _apply_reducer("clusters", state_after_first, pass2_new)

    ids = sorted(c.cluster_id for c in state_after_second)
    assert ids == ["cl_a", "cl_b", "cl_c"], (
        f"Expected pass-1 clusters to survive + pass-2 to add. Got {ids}"
    )


def test_state_reducer_for_verdicts_merges_by_id() -> None:
    """Simulates two critic passes. Pass-1 SUPPORTED verdicts must survive
    pass 2. Same-id collision: pass-2 wins (e.g. NLI override
    flipped a verdict from SUPPORTED to CONTRADICTED on retry)."""
    from multi_agent_synth.schemas import Verdict

    pass1 = [
        Verdict(cluster_id="cl_a", label="SUPPORTED", rationale="r"),
        Verdict(cluster_id="cl_b", label="SUPPORTED", rationale="r"),
    ]
    pass2 = [
        Verdict(cluster_id="cl_c", label="SUPPORTED", rationale="r"),
        # Collision case: cluster_id="cl_b" reappears with a flipped label
        Verdict(cluster_id="cl_b", label="CONTRADICTED", rationale="nli override"),
    ]

    state = _apply_reducer("verdicts", [], pass1)
    state = _apply_reducer("verdicts", state, pass2)

    by_id = {v.cluster_id: v.label for v in state}
    assert by_id == {
        "cl_a": "SUPPORTED",      # pass-1 survives
        "cl_b": "CONTRADICTED",   # pass-2 wins on collision
        "cl_c": "SUPPORTED",      # pass-2 added
    }


def test_state_reducer_for_retry_targets_clears_correctly() -> None:
    """bounded_retry_node clears retry_targets via {'retry_targets': []}.

    With operator.add this was a no-op. With _last_write_wins it clears.
    """
    # Critic emits retry_targets on first pass
    state = _apply_reducer("retry_targets", [], ["cluster_x", "cluster_y"])
    assert state == ["cluster_x", "cluster_y"]

    # bounded_retry_node clears them
    state = _apply_reducer("retry_targets", state, [])
    assert state == [], (
        "retry_targets should be empty after bounded_retry clear but got {state!r}"
    )


def test_operator_add_on_claims_still_accumulates() -> None:
    """Fan-in fields (claims) must still accumulate across multiple researcher results."""
    first_batch = ["claim_a", "claim_b"]
    second_batch = ["claim_c"]

    state = _apply_reducer("claims", [], first_batch)
    state = _apply_reducer("claims", state, second_batch)
    assert state == ["claim_a", "claim_b", "claim_c"], (
        "claims is a fan-in field — it must accumulate, not replace"
    )
