"""DeBERTa-v3 cross-encoder NLI runner for contradiction detection.

Model: cross-encoder/nli-deberta-v3-base (~184M params, Apache 2.0).
API:   sentence_transformers.CrossEncoder (primary recommended path per model card).

Label order (confirmed from model card and H1 verification pass):
  index 0 = contradiction
  index 1 = entailment
  index 2 = neutral
Keyed via _LABEL_ORDER constant — do NOT hardcode numeric indices.

Degradation path: if the model fails to load (e.g. torch/numpy version mismatch
on macOS), sets self._available = False and logs WARNING once. All subsequent
check_* calls return empty results or neutral-default. Pipeline continues unaffected.
Tests may monkey-patch _load() to install a deterministic mock.
"""

from __future__ import annotations

import logging
from typing import Literal

logger = logging.getLogger(__name__)

NLILabel = Literal["entailment", "neutral", "contradiction"]

# Output label order confirmed from cross-encoder/nli-deberta-v3-base model card.
# DO NOT use raw numeric indices — always index via this constant.
_LABEL_ORDER: tuple[str, str, str] = ("contradiction", "entailment", "neutral")

# Contradiction probability threshold for the find_contradictions helper.
# Threshold: contradiction softmax > 0.7 → treat as contradiction.
# Confirmed reasonable per FEVER literature (H4 verification).
_DEFAULT_CONTRADICTION_THRESHOLD: float = 0.7


class MNLIRunner:
    """Singleton wrapper around cross-encoder/nli-deberta-v3-base.

    Lazy-loaded on first use. Pre-tokenizes batches for pairwise NLI runs.
    Model: cross-encoder/nli-deberta-v3-base (~184M params, CPU-safe).

    Smaller variants available as fallback if CPU latency becomes a problem:
      cross-encoder/nli-deberta-v3-small  (~100M params, 87.6% MNLI)
      cross-encoder/nli-deberta-v3-xsmall (~71M  params, 87.8% MNLI)
    These are documented fallbacks only — not the default.
    """

    _instance: MNLIRunner | None = None

    def __init__(self) -> None:
        self._model: object | None = None
        self._available: bool | None = None  # None = not yet tried

    @classmethod
    def get(cls) -> MNLIRunner:
        """Return the process-singleton MNLIRunner, creating it on first call."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def available(self) -> bool:
        """True if the model loaded successfully. False if load failed."""
        # If not tried yet, return True optimistically — will flip on first _load() failure.
        if self._available is None:
            return True
        return self._available

    def _load(self) -> None:
        """Lazy-load cross-encoder/nli-deberta-v3-base on first inference call.

        Sets self._available = False and logs WARNING once if loading fails.
        Subsequent calls are a no-op (fast path via self._model is not None check).
        """
        if self._model is not None:
            return
        if self._available is False:
            return  # Already failed; don't retry on every call
        try:
            from sentence_transformers import CrossEncoder  # type: ignore[import]

            logger.info("Loading NLI model: cross-encoder/nli-deberta-v3-base")
            self._model = CrossEncoder("cross-encoder/nli-deberta-v3-base")
            self._available = True
            logger.info("NLI model loaded successfully")
        except Exception as exc:  # noqa: BLE001
            self._available = False
            logger.warning(
                "NLI model failed to load (torch/numpy version mismatch or network error): %s. "
                "NLI contradiction pass will be skipped for this run. "
                "Pipeline continues with LLM-judge verdicts only.",
                exc,
            )

    def check_pair(self, premise: str, hypothesis: str) -> tuple[NLILabel, float]:
        """Single-pair NLI. Returns (label, confidence).

        confidence is the softmax probability of the winning label.
        Returns ("neutral", 1.0) if model is unavailable.
        """
        self._load()
        if not self._available:
            return ("neutral", 1.0)

        import numpy as np  # type: ignore[import]

        scores = self._model.predict(  # type: ignore[union-attr]
            [(premise, hypothesis)], apply_softmax=True
        )
        probs = scores[0]
        winner_idx = int(np.argmax(probs))
        return _LABEL_ORDER[winner_idx], float(probs[winner_idx])  # type: ignore[return-value]

    def check_pairs_batch(
        self,
        pairs: list[tuple[str, str]],
        batch_size: int = 16,
    ) -> list[tuple[NLILabel, float]]:
        """Batched NLI. Uses CrossEncoder.predict's internal batching.

        Returns list of (label, confidence) in the same order as input pairs.
        Returns empty list if model is unavailable.
        """
        self._load()
        if not self._available:
            return []
        if not pairs:
            return []

        import numpy as np  # type: ignore[import]

        scores = self._model.predict(  # type: ignore[union-attr]
            pairs,
            apply_softmax=True,
            batch_size=batch_size,
            show_progress_bar=False,
        )
        out: list[tuple[NLILabel, float]] = []
        for probs in scores:
            winner_idx = int(np.argmax(probs))
            out.append((_LABEL_ORDER[winner_idx], float(probs[winner_idx])))  # type: ignore[arg-type]
        return out

    # Keep backward compat with Block D stub name
    def check_batch(
        self, pairs: list[tuple[str, str]]
    ) -> list[tuple[NLILabel, float]]:
        """Alias for check_pairs_batch with default batch_size."""
        return self.check_pairs_batch(pairs)

    def find_contradictions(
        self,
        pairs: list[tuple[str, str]],
        threshold: float = _DEFAULT_CONTRADICTION_THRESHOLD,
    ) -> list[tuple[int, float]]:
        """Return [(pair_index, contradiction_prob), ...] for pairs whose contradiction
        probability exceeds `threshold`.

        Note: returns contradiction PROBABILITY specifically (not just the winning label),
        so a pair labeled NEUTRAL with contradiction_prob=0.65 is excluded, but a pair
        labeled CONTRADICTION with prob=0.71 is included. This is intentional — we want
        to catch high-confidence contradiction signal regardless of argmax label.

        Returns empty list if model is unavailable or pairs is empty.
        """
        self._load()
        if not self._available:
            return []
        if not pairs:
            return []

        scores = self._model.predict(  # type: ignore[union-attr]
            pairs,
            apply_softmax=True,
            show_progress_bar=False,
        )
        contradiction_idx = _LABEL_ORDER.index("contradiction")
        out: list[tuple[int, float]] = []
        for i, probs in enumerate(scores):
            c_prob = float(probs[contradiction_idx])
            if c_prob > threshold:
                out.append((i, c_prob))
        return out
