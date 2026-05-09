"""Smoke test: verify package imports and version string."""

import multi_agent_synth


def test_version() -> None:
    assert multi_agent_synth.__version__ == "0.1.0"
