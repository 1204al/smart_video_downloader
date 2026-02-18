from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

import steps.clean_step as clean_step_module
from steps.clean_step import process_target, run_commands, sweep_clean_temp_artifacts


def _prepare_metadata_target(tmp_path: Path) -> tuple[str, Path, Path, Path]:
    downloads_dir = tmp_path / "downloads"
    clean_dir = tmp_path / "clean"
    downloads_dir.mkdir(parents=True, exist_ok=True)
    clean_dir.mkdir(parents=True, exist_ok=True)

    video_path = downloads_dir / "Demo Video [abc123xy].mkv"
    video_path.write_bytes(b"fake-video")
    metadata_path = downloads_dir / f"{video_path.stem}.sponsorblock.json"
    metadata_path.write_text(
        json.dumps(
            {
                "video_id": "abc123xy",
                "segments": [
                    {
                        "actionType": "skip",
                        "category": "sponsor",
                        "segment": [1.0, 2.0],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return str(metadata_path), downloads_dir, clean_dir, video_path


def test_sweep_stale_temp_artifacts_keeps_clean_videos(tmp_path: Path) -> None:
    clean_dir = tmp_path / "clean"
    clean_dir.mkdir(parents=True, exist_ok=True)

    stale_tmp_dir = clean_dir / ".tmp_old_run"
    stale_tmp_dir.mkdir()
    (stale_tmp_dir / "part_000.mkv").write_bytes(b"temp")
    stale_command_file = clean_dir / "video.ffmpeg_commands.sh"
    stale_command_file.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    clean_video = clean_dir / "video.clean.mkv"
    clean_video.write_bytes(b"final")

    removed, failed = sweep_clean_temp_artifacts(clean_dir)

    assert failed == []
    assert sorted(path.name for path in removed) == [".tmp_old_run", "video.ffmpeg_commands.sh"]
    assert not stale_tmp_dir.exists()
    assert not stale_command_file.exists()
    assert clean_video.exists()


def test_run_commands_removes_tmp_dir_on_ffmpeg_failure_when_not_debug(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_dir = tmp_path / "clean" / ".tmp_demo"
    concat_list_path = tmp_dir / "concat.txt"
    part_paths = [tmp_dir / "part_000.mkv"]
    ffmpeg_cmds = [
        ["ffmpeg", "-y", "-i", "in.mkv", str(part_paths[0])],
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list_path), "out.mkv"],
    ]

    def fake_run(*args, **kwargs):
        raise subprocess.CalledProcessError(returncode=1, cmd=args[0])

    monkeypatch.setattr(clean_step_module.subprocess, "run", fake_run)

    with pytest.raises(subprocess.CalledProcessError):
        run_commands(
            ffmpeg_cmds=ffmpeg_cmds,
            tmp_dir=tmp_dir,
            concat_list_path=concat_list_path,
            part_paths=part_paths,
            no_delete=False,
        )

    assert not tmp_dir.exists()


def test_process_target_failure_removes_command_and_partial_output_when_not_debug(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target, downloads_dir, clean_dir, video_path = _prepare_metadata_target(tmp_path)

    monkeypatch.setattr(clean_step_module, "probe_duration_seconds", lambda *_: 10.0)

    def fake_run_commands(ffmpeg_cmds, *_args, **kwargs):
        assert kwargs["no_delete"] is False
        partial_output = Path(ffmpeg_cmds[-1][-1])
        partial_output.write_bytes(b"partial")
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(clean_step_module, "run_commands", fake_run_commands)

    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        process_target(
            target=target,
            downloads_dir=downloads_dir,
            clean_dir=clean_dir,
            run=True,
            debug_no_delete=False,
            skip_preview=False,
        )

    command_file = clean_dir / f"{video_path.stem}.ffmpeg_commands.sh"
    output_path = clean_dir / f"{video_path.stem}.clean{video_path.suffix}"
    assert not command_file.exists()
    assert not output_path.exists()


def test_process_target_failure_keeps_artifacts_in_debug_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target, downloads_dir, clean_dir, video_path = _prepare_metadata_target(tmp_path)

    monkeypatch.setattr(clean_step_module, "probe_duration_seconds", lambda *_: 10.0)

    def fake_run_commands(ffmpeg_cmds, *_args, **kwargs):
        assert kwargs["no_delete"] is True
        partial_output = Path(ffmpeg_cmds[-1][-1])
        partial_output.write_bytes(b"partial")
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(clean_step_module, "run_commands", fake_run_commands)

    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        process_target(
            target=target,
            downloads_dir=downloads_dir,
            clean_dir=clean_dir,
            run=True,
            debug_no_delete=True,
            skip_preview=False,
        )

    command_file = clean_dir / f"{video_path.stem}.ffmpeg_commands.sh"
    output_path = clean_dir / f"{video_path.stem}.clean{video_path.suffix}"
    assert command_file.exists()
    assert output_path.exists()
