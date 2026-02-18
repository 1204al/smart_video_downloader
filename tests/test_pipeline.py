from __future__ import annotations

import pytest

import pipeline as pipeline_module
from pipeline import PipelineStageError, run_pipeline


def test_run_pipeline_calls_all_stages_and_uses_debug_quality(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, dict] = {}

    def fake_download_batch(**kwargs):
        called["download"] = kwargs
        return 1, 0

    def fake_metadata_batch(**kwargs):
        called["metadata"] = kwargs
        return 1, 0

    def fake_clean_batch(**kwargs):
        called["clean"] = kwargs
        return 1, 0

    monkeypatch.setattr(pipeline_module, "run_download_batch", fake_download_batch)
    monkeypatch.setattr(pipeline_module, "run_metadata_batch", fake_metadata_batch)
    monkeypatch.setattr(pipeline_module, "run_clean_batch", fake_clean_batch)

    result = run_pipeline(
        input_source="https://www.youtube.com/watch?v=pLtHyLlLt4Y",
        debug=True,
        downloads_dir="downloads",
        clean_dir="clean",
    )

    assert called["download"]["quality"] == "test"
    assert called["download"]["debug_no_delete"] is True
    assert called["metadata"]["downloads_dir"] == "downloads"
    assert called["clean"]["debug_no_delete"] is True
    assert result["stages"]["clean"]["failures"] == 0


def test_run_pipeline_raises_when_stage_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline_module, "run_download_batch", lambda **_: (0, 1))

    with pytest.raises(PipelineStageError, match="download stage failed"):
        run_pipeline(
            input_source="https://www.youtube.com/watch?v=pLtHyLlLt4Y",
            debug=False,
            downloads_dir="downloads",
            clean_dir="clean",
        )
