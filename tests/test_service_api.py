from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient
import pytest

import service_api as service_api_module
from config import AppConfig
from service_api import create_app


def test_post_jobs_and_get_job(app_config: AppConfig) -> None:
    client = TestClient(create_app(app_config))

    response = client.post("/jobs", json={"input_source": "https://www.youtube.com/watch?v=pLtHyLlLt4Y"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert len(payload["job_ids"]) == 1

    job_id = payload["job_ids"][0]
    status = client.get(f"/jobs/{job_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "queued"


def test_post_jobs_deduplicates_active_input(app_config: AppConfig) -> None:
    client = TestClient(create_app(app_config))

    first = client.post("/jobs", json={"input_source": "https://www.youtube.com/watch?v=Mb6H7trzMfI"})
    second = client.post("/jobs", json={"input_source": "https://www.youtube.com/watch?v=Mb6H7trzMfI"})

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["job_ids"][0] == second.json()["job_ids"][0]


def test_post_jobs_file_enqueues_multiple_lines(app_config: AppConfig, test_links: list[str]) -> None:
    client = TestClient(create_app(app_config))
    content = "\n".join(test_links) + "\n"

    response = client.post(
        "/jobs-file",
        files={"file": ("links.txt", content.encode("utf-8"), "text/plain")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert len(payload["job_ids"]) == len(test_links)


def test_run_now_requires_debug_mode(app_config: AppConfig) -> None:
    client = TestClient(create_app(app_config))

    response = client.post("/jobs/run-now", json={"input_source": "https://www.youtube.com/watch?v=jTU5N9IfKl0"})

    assert response.status_code == 403


def test_run_now_executes_pipeline_in_debug_mode(
    debug_app_config: AppConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run_pipeline(**kwargs):
        return {
            "input_source": kwargs["input_source"],
            "quality": "test",
            "debug": True,
            "stages": {
                "download": {"successes": 1, "failures": 0},
                "metadata": {"successes": 1, "failures": 0},
                "clean": {"successes": 1, "failures": 0},
            },
        }

    monkeypatch.setattr(service_api_module, "run_pipeline", fake_run_pipeline)
    cfg = replace(debug_app_config, debug=True)
    client = TestClient(create_app(cfg))

    response = client.post("/jobs/run-now", json={"input_source": "https://www.youtube.com/watch?v=UM83ZG2hvTM"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["results"][0]["ok"] is True
