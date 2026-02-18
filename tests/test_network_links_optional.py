from __future__ import annotations

import os
from pathlib import Path

import pytest

from steps.metadata_step import run_metadata_batch


@pytest.mark.network
@pytest.mark.skipif(
    os.getenv("RUN_REAL_LINK_TESTS", "").strip().lower() not in {"1", "true", "yes", "on"},
    reason="Set RUN_REAL_LINK_TESTS=true to run real-network tests for provided YouTube links.",
)
def test_metadata_batch_with_provided_links_runs(tmp_path: Path) -> None:
    links_file = Path(__file__).parent / "data" / "test_links.txt"
    output_dir = tmp_path / "downloads"

    successes, failures = run_metadata_batch(
        input_source=str(links_file),
        output_dir=str(output_dir),
        downloads_dir=str(output_dir),
    )

    # We keep this tolerant to transient network/API behavior,
    # while still validating the batch processes all inputs.
    assert successes + failures == 4
    assert successes >= 1
