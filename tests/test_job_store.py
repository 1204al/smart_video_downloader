from __future__ import annotations

from pathlib import Path

from job_store import (
    JobStore,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
)


def _make_store(tmp_path: Path, max_attempts: int = 2) -> JobStore:
    return JobStore(
        queue_file=tmp_path / "queue.jsonl",
        results_file=tmp_path / "results.jsonl",
        lock_file=tmp_path / ".queue.lock",
        max_attempts=max_attempts,
    )


def test_enqueue_deduplicates_active_input(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    rows = store.enqueue_many(["https://www.youtube.com/watch?v=pLtHyLlLt4Y", "https://www.youtube.com/watch?v=pLtHyLlLt4Y"])

    assert len(rows) == 2
    assert rows[0]["job_id"] == rows[1]["job_id"]
    assert rows[1]["deduplicated"] is True
    job = store.get_job(rows[0]["job_id"])
    assert job is not None
    assert job["status"] == STATUS_QUEUED


def test_enqueue_same_input_when_running_returns_same_job(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    first_job_id = store.enqueue_many(["videoA"])[0]["job_id"]

    claimed = store.claim_next(worker_id="worker-1")
    assert claimed is not None
    assert claimed["job_id"] == first_job_id
    assert claimed["status"] == STATUS_RUNNING

    dedup = store.enqueue_many(["videoA"])

    assert dedup[0]["job_id"] == first_job_id
    assert dedup[0]["status"] == STATUS_RUNNING
    assert dedup[0]["deduplicated"] is True


def test_finished_job_allows_new_enqueue_for_same_input(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    first = store.enqueue_many(["videoB"])[0]["job_id"]

    claimed = store.claim_next(worker_id="worker-1")
    assert claimed is not None
    store.mark_done(job_id=first, result={"ok": True})

    second = store.enqueue_many(["videoB"])[0]

    assert second["deduplicated"] is False
    assert second["job_id"] != first


def test_retry_then_fail_transition(tmp_path: Path) -> None:
    store = _make_store(tmp_path, max_attempts=2)
    job_id = store.enqueue_many(["videoC"])[0]["job_id"]

    first_claim = store.claim_next(worker_id="worker-1")
    assert first_claim is not None
    _, status1 = store.mark_failed_or_retry(job_id=job_id, error="boom")
    assert status1 == STATUS_QUEUED

    second_claim = store.claim_next(worker_id="worker-1")
    assert second_claim is not None
    _, status2 = store.mark_failed_or_retry(job_id=job_id, error="boom-again")
    assert status2 == STATUS_FAILED

    latest = store.get_job(job_id)
    assert latest is not None
    assert latest["status"] == STATUS_FAILED
    assert latest["attempts"] == 2


def test_mark_done_writes_result_record(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    job_id = store.enqueue_many(["videoD"])[0]["job_id"]

    claimed = store.claim_next(worker_id="worker-1")
    assert claimed is not None
    done = store.mark_done(job_id=job_id, result={"value": 42})

    assert done is not None
    assert done["status"] == STATUS_DONE
    results_text = (tmp_path / "results.jsonl").read_text(encoding="utf-8")
    assert job_id in results_text
    assert '"status": "done"' in results_text
