from __future__ import annotations

import worker as worker_module
from config import AppConfig
from job_store import JobStore


def _store_for_config(config: AppConfig) -> JobStore:
    return JobStore(
        queue_file=config.queue_file,
        results_file=config.results_file,
        lock_file=config.queue_lock_file,
        max_attempts=config.max_attempts,
    )


def test_worker_processes_job_and_marks_done(
    app_config: AppConfig,
    monkeypatch,
) -> None:
    store = _store_for_config(app_config)
    job_id = store.enqueue_many(["https://www.youtube.com/watch?v=pLtHyLlLt4Y"])[0]["job_id"]

    def fake_run_pipeline(**kwargs):
        return {"input_source": kwargs["input_source"], "ok": True}

    monkeypatch.setattr(worker_module, "run_pipeline", fake_run_pipeline)

    worker_module.run_worker(app_config, run_once=True)

    job = store.get_job(job_id)
    assert job is not None
    assert job["status"] == "done"
    assert job["result"]["ok"] is True


def test_worker_retries_and_then_fails(
    app_config: AppConfig,
    monkeypatch,
) -> None:
    store = _store_for_config(app_config)
    job_id = store.enqueue_many(["https://www.youtube.com/watch?v=Mb6H7trzMfI"])[0]["job_id"]

    def fake_run_pipeline(**kwargs):
        raise RuntimeError("simulated pipeline failure")

    monkeypatch.setattr(worker_module, "run_pipeline", fake_run_pipeline)

    worker_module.run_worker(app_config, run_once=True)
    first = store.get_job(job_id)
    assert first is not None
    assert first["status"] == "queued"
    assert first["attempts"] == 1

    worker_module.run_worker(app_config, run_once=True)
    second = store.get_job(job_id)
    assert second is not None
    assert second["status"] == "failed"
    assert second["attempts"] == 2
    assert "RuntimeError" in (second.get("error") or "")
