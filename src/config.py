from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from env import env_flag_is_true, load_env_file


@dataclass(frozen=True)
class AppConfig:
    debug: bool
    max_attempts: int
    downloads_dir: Path
    clean_dir: Path
    queue_file: Path
    results_file: Path
    queue_lock_file: Path
    pipeline_lock_file: Path
    worker_poll_seconds: float
    service_host: str
    service_port: int


def _env_int(key: str, default: int, minimum: int) -> int:
    raw = os.getenv(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _env_float(key: str, default: float, minimum: float) -> float:
    raw = os.getenv(key)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(minimum, value)


def load_config(env_path: Path | None = None) -> AppConfig:
    env_file = env_path or Path(".env")
    load_env_file(env_file)

    debug = env_flag_is_true(os.getenv("DEBUG"))
    max_attempts = _env_int("MAX_ATTEMPTS", default=2, minimum=1)

    downloads_dir = Path(os.getenv("DOWNLOADS_DIR", "downloads"))
    clean_dir = Path(os.getenv("CLEAN_DIR", "clean"))

    queue_file = Path(os.getenv("QUEUE_FILE", "queue.jsonl"))
    results_file = Path(os.getenv("RESULTS_FILE", "results.jsonl"))
    queue_lock_file = Path(os.getenv("QUEUE_LOCK_FILE", ".queue.lock"))
    pipeline_lock_file = Path(os.getenv("PIPELINE_LOCK_FILE", ".pipeline.lock"))

    worker_poll_seconds = _env_float("WORKER_POLL_SECONDS", default=2.0, minimum=0.2)
    service_host = os.getenv("SERVICE_HOST", "0.0.0.0")
    service_port = _env_int("SERVICE_PORT", default=8000, minimum=1)

    return AppConfig(
        debug=debug,
        max_attempts=max_attempts,
        downloads_dir=downloads_dir,
        clean_dir=clean_dir,
        queue_file=queue_file,
        results_file=results_file,
        queue_lock_file=queue_lock_file,
        pipeline_lock_file=pipeline_lock_file,
        worker_poll_seconds=worker_poll_seconds,
        service_host=service_host,
        service_port=service_port,
    )
