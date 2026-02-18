from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from config import AppConfig, load_config
from file_lock import file_lock
from input_sources import expand_input_source
from job_store import JobStore
from logging_utils import setup_logger
from pipeline import run_pipeline


class EnqueueRequest(BaseModel):
    input_source: str = Field(..., min_length=1)


class JobResponse(BaseModel):
    job_id: str
    status: str
    attempts: int
    max_attempts: int
    result: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class ServiceRuntime:
    config: AppConfig
    store: JobStore


def _parse_text_lines(content: str) -> list[str]:
    lines: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


def _build_store(config: AppConfig) -> JobStore:
    return JobStore(
        queue_file=config.queue_file,
        results_file=config.results_file,
        lock_file=config.queue_lock_file,
        max_attempts=config.max_attempts,
    )


def _to_job_payload(job: dict) -> dict:
    return {
        "job_id": str(job.get("job_id") or ""),
        "status": str(job.get("status") or "unknown"),
        "attempts": int(job.get("attempts") or 0),
        "max_attempts": int(job.get("max_attempts") or 0),
        "result": job.get("result"),
        "error": job.get("error"),
    }


def create_app(config: AppConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    logger = setup_logger("service", cfg.debug)
    runtime = ServiceRuntime(config=cfg, store=_build_store(cfg))

    app = FastAPI(title="youtube-smart-downloader", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.post("/jobs")
    def enqueue_jobs(payload: EnqueueRequest) -> dict:
        try:
            inputs = expand_input_source(payload.input_source)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not inputs:
            raise HTTPException(status_code=400, detail="No inputs found")

        rows = runtime.store.enqueue_many(inputs)
        job_ids = [str(row["job_id"]) for row in rows]
        logger.info("Enqueued jobs count=%s", len(job_ids))

        return {
            "ok": True,
            "job_ids": job_ids,
            "jobs": [{"job_id": row["job_id"], "status": row["status"]} for row in rows],
        }

    @app.post("/jobs-file")
    async def enqueue_jobs_file(file: UploadFile = File(...)) -> dict:
        raw = await file.read()
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="Upload must be UTF-8 text") from exc

        inputs = _parse_text_lines(content)
        if not inputs:
            raise HTTPException(status_code=400, detail="Uploaded file has no valid input lines")

        rows = runtime.store.enqueue_many(inputs)
        job_ids = [str(row["job_id"]) for row in rows]
        logger.info("Enqueued jobs from file count=%s filename=%s", len(job_ids), file.filename)

        return {
            "ok": True,
            "job_ids": job_ids,
            "jobs": [{"job_id": row["job_id"], "status": row["status"]} for row in rows],
        }

    @app.get("/jobs/{job_id}", response_model=JobResponse)
    def get_job(job_id: str) -> dict:
        job = runtime.store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return _to_job_payload(job)

    @app.post("/jobs/run-now")
    def run_now(payload: EnqueueRequest) -> dict:
        if not runtime.config.debug:
            raise HTTPException(status_code=403, detail="/jobs/run-now is only enabled when DEBUG=true")

        try:
            inputs = expand_input_source(payload.input_source)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        results: list[dict] = []
        all_ok = True
        for input_source in inputs:
            try:
                # Keep same concurrency guard as worker.
                with file_lock(runtime.config.pipeline_lock_file):
                    result = run_pipeline(
                        input_source=input_source,
                        debug=runtime.config.debug,
                        downloads_dir=str(runtime.config.downloads_dir),
                        clean_dir=str(runtime.config.clean_dir),
                        logger=logger,
                    )
                results.append({"input_source": input_source, "ok": True, "result": result})
            except Exception as exc:
                all_ok = False
                results.append({"input_source": input_source, "ok": False, "error": str(exc)})

        return {
            "ok": all_ok,
            "results": results,
        }

    return app


app = create_app()
