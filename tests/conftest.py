from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from config import AppConfig


@pytest.fixture
def app_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        debug=False,
        max_attempts=2,
        downloads_dir=tmp_path / "downloads",
        clean_dir=tmp_path / "clean",
        queue_file=tmp_path / "queue.jsonl",
        results_file=tmp_path / "results.jsonl",
        queue_lock_file=tmp_path / ".queue.lock",
        pipeline_lock_file=tmp_path / ".pipeline.lock",
        worker_poll_seconds=0.01,
        service_host="127.0.0.1",
        service_port=8000,
    )


@pytest.fixture
def debug_app_config(app_config: AppConfig) -> AppConfig:
    return replace(app_config, debug=True)


@pytest.fixture
def test_links() -> list[str]:
    links_file = Path(__file__).parent / "data" / "test_links.txt"
    return [line.strip() for line in links_file.read_text(encoding="utf-8").splitlines() if line.strip()]
