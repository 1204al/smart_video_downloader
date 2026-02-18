from __future__ import annotations

import os
import socket
import time
import traceback

from config import AppConfig
from file_lock import file_lock
from job_store import JobStore, STATUS_FAILED, STATUS_QUEUED
from logging_utils import setup_logger
from pipeline import run_pipeline


def build_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def build_job_store(config: AppConfig) -> JobStore:
    return JobStore(
        queue_file=config.queue_file,
        results_file=config.results_file,
        lock_file=config.queue_lock_file,
        max_attempts=config.max_attempts,
    )


def run_worker(config: AppConfig, *, run_once: bool = False) -> None:
    logger = setup_logger("worker", config.debug)
    store = build_job_store(config)
    worker_id = build_worker_id()

    logger.info(
        "Worker started worker_id=%s poll=%.2fs max_attempts=%s",
        worker_id,
        config.worker_poll_seconds,
        config.max_attempts,
    )

    processed = 0
    while True:
        job = store.claim_next(worker_id=worker_id)
        if not job:
            if run_once:
                logger.info("No queued jobs. Exiting.")
                return
            time.sleep(config.worker_poll_seconds)
            continue

        processed += 1
        job_id = str(job["job_id"])
        input_source = str(job["input_source"])
        attempts = int(job.get("attempts") or 0)
        max_attempts = int(job.get("max_attempts") or config.max_attempts)

        logger.info(
            "Claimed job job_id=%s input=%s attempt=%s/%s",
            job_id,
            input_source,
            attempts,
            max_attempts,
        )

        try:
            # Single-pipeline guard for ffmpeg/tmp collisions.
            with file_lock(config.pipeline_lock_file):
                result = run_pipeline(
                    input_source=input_source,
                    debug=config.debug,
                    downloads_dir=str(config.downloads_dir),
                    clean_dir=str(config.clean_dir),
                    logger=logger,
                )
            store.mark_done(job_id=job_id, result=result)
            logger.info("Job done job_id=%s", job_id)
        except Exception:
            error = traceback.format_exc()
            _, next_status = store.mark_failed_or_retry(job_id=job_id, error=error)
            if next_status == STATUS_QUEUED:
                logger.warning("Job failed and re-queued job_id=%s", job_id)
            elif next_status == STATUS_FAILED:
                logger.error("Job failed permanently job_id=%s", job_id)
            else:
                logger.error("Job update failed after error job_id=%s", job_id)

        if run_once and processed >= 1:
            logger.info("Processed one job. Exiting due to --once.")
            return
