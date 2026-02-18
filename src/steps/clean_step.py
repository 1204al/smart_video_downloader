from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from urllib.parse import parse_qs, urlparse

from config import load_config
from input_sources import VIDEO_EXTENSIONS

TEST_VIDEO_URL = "https://www.youtube.com/watch?v=pLtHyLlLt4Y"
DEFAULT_SKIP_CATEGORIES = {"sponsor", "selfpromo"}
METADATA_SUFFIX = ".sponsorblock.json"
TEMP_DIR_PREFIX = ".tmp_"
COMMAND_SCRIPT_SUFFIX = ".ffmpeg_commands.sh"


def parse_args(
    *,
    default_downloads_dir: str,
    default_clean_dir: str,
    default_debug_no_delete: bool,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate and optionally run ffmpeg commands that cut skip segments "
            "(sponsor/selfpromo by default) using SponsorBlock metadata."
        )
    )
    parser.add_argument(
        "input_source",
        nargs="?",
        default=TEST_VIDEO_URL,
        help=(
            "Metadata file path, local video file path, YouTube URL/video ID, "
            "or path to a text file with one item per line."
        ),
    )
    parser.add_argument(
        "--downloads-dir",
        default=default_downloads_dir,
        help="Folder where source videos and metadata are stored.",
    )
    parser.add_argument(
        "--clean-dir",
        default=default_clean_dir,
        help="Folder where cleaned videos and generated commands are saved.",
    )
    parser.add_argument(
        "--run",
        dest="run",
        action="store_true",
        default=True,
        help="Run generated ffmpeg commands (default).",
    )
    parser.add_argument(
        "--no-run",
        dest="run",
        action="store_false",
        help="Only generate and print commands, do not run ffmpeg.",
    )
    parser.add_argument(
        "--debug-no-delete",
        "--debug",
        dest="debug_no_delete",
        action="store_true",
        default=default_debug_no_delete,
        help="Debug mode: keep temp/source/metadata/command files (no deletions).",
    )
    parser.add_argument(
        "--skip-preview",
        action="store_true",
        help="Also cut SponsorBlock preview segments (default: keep preview).",
    )
    return parser.parse_args()


def is_url(value: str) -> bool:
    value = value.strip()
    return value.startswith(("http://", "https://"))


def resolve_inputs(input_source: str) -> list[str]:
    candidate = Path(input_source)
    if is_url(input_source):
        return [input_source.strip()]
    if candidate.exists():
        if not candidate.is_file():
            raise ValueError(f"Input path is not a file: {candidate}")
        if candidate.suffix.lower() == ".json" or candidate.suffix.lower() in VIDEO_EXTENSIONS:
            return [str(candidate)]

        entries: list[str] = []
        for line in candidate.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            entries.append(stripped)
        if not entries:
            raise ValueError(f"Input file is empty: {candidate}")
        return entries
    return [input_source.strip()]


def extract_video_id(url_or_id: str) -> str:
    if "://" not in url_or_id:
        return url_or_id.strip()

    parsed = urlparse(url_or_id)
    host = parsed.netloc.lower()
    if host.endswith("youtu.be"):
        return parsed.path.strip("/").split("/")[0]

    if "youtube.com" in host:
        video_id = parse_qs(parsed.query).get("v", [""])[0]
        if video_id:
            return video_id

    raise ValueError(f"Could not extract YouTube video ID from: {url_or_id}")


def marker_video_id_from_name(name: str) -> str | None:
    match = re.search(r"\[([A-Za-z0-9_-]{6,})\]", name)
    if not match:
        return None
    return match.group(1)


def find_metadata_by_video_id(video_id: str, downloads_dir: Path) -> Path:
    if not downloads_dir.exists():
        raise FileNotFoundError(f"Downloads directory not found: {downloads_dir}")

    marker = f"[{video_id}]"
    candidates = [
        path
        for path in downloads_dir.iterdir()
        if path.is_file()
        and path.name.endswith(METADATA_SUFFIX)
        and (marker in path.name or path.name == f"{video_id}{METADATA_SUFFIX}")
    ]
    if not candidates:
        raise FileNotFoundError(f"Metadata not found for video id {video_id} in {downloads_dir}")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def find_video_by_video_id(video_id: str, downloads_dir: Path) -> Path:
    if not downloads_dir.exists():
        raise FileNotFoundError(f"Downloads directory not found: {downloads_dir}")

    marker = f"[{video_id}]"
    candidates = [
        path
        for path in downloads_dir.iterdir()
        if path.is_file() and marker in path.name and path.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if not candidates:
        raise FileNotFoundError(f"Video not found for video id {video_id} in {downloads_dir}")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def resolve_metadata_path(target: str, downloads_dir: Path) -> Path:
    path = Path(target)
    if path.exists() and path.is_file():
        if path.name.endswith(METADATA_SUFFIX):
            return path
        if path.suffix.lower() in VIDEO_EXTENSIONS:
            same_dir_candidate = path.with_name(f"{path.stem}{METADATA_SUFFIX}")
            if same_dir_candidate.exists():
                return same_dir_candidate

            downloads_candidate = downloads_dir / f"{path.stem}{METADATA_SUFFIX}"
            if downloads_candidate.exists():
                return downloads_candidate

            maybe_id = marker_video_id_from_name(path.stem)
            if maybe_id:
                return find_metadata_by_video_id(maybe_id, downloads_dir)

            raise FileNotFoundError(f"Metadata not found for local video: {path}")

        raise ValueError(f"Unsupported file input (need metadata .json, URL/ID, or list file): {path}")

    video_id = extract_video_id(target)
    return find_metadata_by_video_id(video_id, downloads_dir)


def load_metadata(metadata_path: Path) -> dict:
    payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid metadata format: {metadata_path}")
    return payload


def find_video_for_metadata(metadata_path: Path, video_id: str, downloads_dir: Path) -> Path:
    stem = metadata_path.name.removesuffix(METADATA_SUFFIX)
    search_dirs = [metadata_path.parent, downloads_dir]

    for directory in search_dirs:
        if not directory.exists():
            continue
        for ext in VIDEO_EXTENSIONS:
            candidate = directory / f"{stem}{ext}"
            if candidate.exists() and candidate.is_file():
                return candidate

    marker = f"[{video_id}]"
    candidates: list[Path] = []
    for directory in search_dirs:
        if not directory.exists():
            continue
        for path in directory.iterdir():
            if path.is_file() and marker in path.name and path.suffix.lower() in VIDEO_EXTENSIONS:
                candidates.append(path)

    if not candidates:
        raise FileNotFoundError(f"Video file not found for metadata {metadata_path}")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def probe_duration_seconds(video_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=nokey=1:noprint_wrappers=1",
        str(video_path),
    ]
    result = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return float(result.stdout.strip())


def merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    sorted_intervals = sorted(intervals, key=lambda item: item[0])
    merged: list[tuple[float, float]] = [sorted_intervals[0]]
    for start, end in sorted_intervals[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def select_skip_intervals(payload: dict, skip_categories: set[str]) -> list[tuple[float, float]]:
    intervals: list[tuple[float, float]] = []
    for segment in payload.get("segments", []):
        if not isinstance(segment, dict):
            continue
        if segment.get("actionType") != "skip":
            continue
        if segment.get("category") not in skip_categories:
            continue
        bounds = segment.get("segment")
        if not isinstance(bounds, list) or len(bounds) != 2:
            continue
        start = max(0.0, float(bounds[0]))
        end = max(0.0, float(bounds[1]))
        if end - start > 0.01:
            intervals.append((start, end))
    return merge_intervals(intervals)


def invert_intervals(skip_intervals: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    if duration <= 0:
        return []
    if not skip_intervals:
        return [(0.0, duration)]

    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in skip_intervals:
        start = max(0.0, min(start, duration))
        end = max(0.0, min(end, duration))
        if start > cursor + 0.01:
            keep.append((cursor, start))
        cursor = max(cursor, end)
    if duration > cursor + 0.01:
        keep.append((cursor, duration))
    return keep


def shell_join(args: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in args)


def safe_token(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return token or "video"


def is_clean_temp_artifact(path: Path) -> bool:
    if path.is_dir() and path.name.startswith(TEMP_DIR_PREFIX):
        return True
    return path.is_file() and path.name.endswith(COMMAND_SCRIPT_SUFFIX)


def sweep_clean_temp_artifacts(clean_dir: Path) -> tuple[list[Path], list[tuple[Path, str]]]:
    removed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    if not clean_dir.exists():
        print(f"[cleanup] Temp sweep skipped, clean directory not found: {clean_dir}")
        return removed, failed

    for candidate in clean_dir.iterdir():
        if not is_clean_temp_artifact(candidate):
            continue
        try:
            if candidate.is_dir():
                shutil.rmtree(candidate, ignore_errors=False)
            else:
                candidate.unlink(missing_ok=True)
            removed.append(candidate)
        except OSError as exc:
            failed.append((candidate, str(exc)))

    print(f"[cleanup] Temp sweep in {clean_dir}: removed={len(removed)} failed={len(failed)}")
    for path in removed:
        print(f"[cleanup] Removed temp artifact: {path}")
    for path, error in failed:
        print(f"[cleanup] Failed to remove temp artifact {path}: {error}")
    return removed, failed


def build_ffmpeg_commands(
    video_path: Path,
    keep_intervals: list[tuple[float, float]],
    clean_dir: Path,
) -> tuple[list[list[str]], list[str], Path, Path, Path]:
    clean_dir.mkdir(parents=True, exist_ok=True)
    ext = video_path.suffix or ".mkv"
    output_path = clean_dir / f"{video_path.stem}.clean{ext}"
    tmp_dir = clean_dir / f".tmp_{safe_token(video_path.stem)}"
    concat_list_path = tmp_dir / "concat.txt"

    ffmpeg_cmds: list[list[str]] = []
    shell_lines: list[str] = [f"mkdir -p {shlex.quote(str(tmp_dir))}"]

    for idx, (start, end) in enumerate(keep_intervals):
        part = tmp_dir / f"part_{idx:03d}{ext}"
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(video_path),
            "-map",
            "0",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-c:s",
            "copy",
            "-c:d",
            "copy",
            "-c:t",
            "copy",
            str(part),
        ]
        ffmpeg_cmds.append(cmd)
        shell_lines.append(shell_join(cmd))

    concat_cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list_path),
        "-map",
        "0",
        "-c",
        "copy",
        str(output_path),
    ]
    ffmpeg_cmds.append(concat_cmd)
    shell_lines.append(shell_join(concat_cmd))
    return ffmpeg_cmds, shell_lines, output_path, tmp_dir, concat_list_path


def write_concat_list(concat_list_path: Path, parts: list[Path]) -> None:
    lines = [f"file '{part.resolve()}'" for part in parts]
    concat_list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_commands(
    ffmpeg_cmds: list[list[str]],
    tmp_dir: Path,
    concat_list_path: Path,
    part_paths: list[Path],
    no_delete: bool = False,
) -> None:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        for cmd in ffmpeg_cmds[:-1]:
            subprocess.run(cmd, check=True)
        write_concat_list(concat_list_path, part_paths)
        subprocess.run(ffmpeg_cmds[-1], check=True)
    finally:
        if no_delete:
            print(f"[debug-no-delete] Keeping temp directory: {tmp_dir}")
        else:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def copy_video_to_clean(video_path: Path, clean_dir: Path) -> Path:
    clean_dir.mkdir(parents=True, exist_ok=True)
    output_path = clean_dir / f"{video_path.stem}.clean{video_path.suffix or '.mkv'}"
    shutil.copy2(video_path, output_path)
    return output_path


def remove_file_if_exists(path: Path | None, no_delete: bool = False) -> None:
    if path is None:
        return
    if no_delete:
        print(f"[debug-no-delete] Would remove file: {path}")
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def path_is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def cleanup_after_success(
    video_path: Path,
    metadata_path: Path | None,
    command_file: Path | None,
    downloads_dir: Path,
    no_delete: bool = False,
) -> None:
    if path_is_within(video_path, downloads_dir):
        remove_file_if_exists(video_path, no_delete=no_delete)
    if metadata_path and path_is_within(metadata_path, downloads_dir):
        remove_file_if_exists(metadata_path, no_delete=no_delete)
    remove_file_if_exists(command_file, no_delete=no_delete)


def cleanup_failed_target_artifacts(
    *,
    output_path: Path,
    command_file: Path | None,
    no_delete: bool,
) -> tuple[list[Path], list[tuple[Path, str]]]:
    artifacts = [path for path in (command_file, output_path) if path is not None]
    if no_delete:
        if artifacts:
            joined = ", ".join(str(path) for path in artifacts)
            print(f"[debug-no-delete] Keeping target artifacts after failure: {joined}")
        return [], []

    removed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    for artifact in artifacts:
        existed = artifact.exists()
        try:
            artifact.unlink(missing_ok=True)
            if existed:
                removed.append(artifact)
        except OSError as exc:
            failed.append((artifact, str(exc)))

    print(f"[cleanup] Target failure cleanup: removed={len(removed)} failed={len(failed)}")
    for path in removed:
        print(f"[cleanup] Removed after failure: {path}")
    for path, error in failed:
        print(f"[cleanup] Failed to remove after failure {path}: {error}")
    return removed, failed


def resolve_video_without_metadata(target: str, downloads_dir: Path) -> Path:
    target_path = Path(target)
    if target_path.exists() and target_path.is_file() and target_path.suffix.lower() in VIDEO_EXTENSIONS:
        return target_path
    video_id = extract_video_id(target)
    return find_video_by_video_id(video_id, downloads_dir)


def process_target(
    target: str,
    downloads_dir: Path,
    clean_dir: Path,
    run: bool,
    debug_no_delete: bool = False,
    skip_preview: bool = False,
) -> tuple[Path, Path | None]:
    metadata_path: Path | None = None
    payload: dict | None = None
    command_file: Path | None = None

    try:
        metadata_path = resolve_metadata_path(target, downloads_dir)
        payload = load_metadata(metadata_path)
    except Exception as exc:
        print(f"Metadata unavailable for {target}, copying original video: {exc}")

    if metadata_path and payload:
        video_id = str(payload.get("video_id") or marker_video_id_from_name(metadata_path.name) or "")
        if not video_id:
            raise ValueError(f"Could not determine video_id from metadata: {metadata_path}")
        video_path = find_video_for_metadata(metadata_path, video_id, downloads_dir)
    else:
        video_path = resolve_video_without_metadata(target, downloads_dir)

    if not metadata_path or not payload or not payload.get("segments"):
        output_path = copy_video_to_clean(video_path, clean_dir)
        fallback_command_file = clean_dir / f"{video_path.stem}.ffmpeg_commands.sh"
        print(f"Source video: {video_path}")
        print("Metadata: missing or empty, copied without cuts.")
        print(f"Clean output: {output_path}")
        if run:
            cleanup_after_success(
                video_path,
                metadata_path,
                fallback_command_file,
                downloads_dir=downloads_dir,
                no_delete=debug_no_delete,
            )
        return output_path, None

    duration = probe_duration_seconds(video_path)
    skip_categories = set(DEFAULT_SKIP_CATEGORIES)
    if skip_preview:
        skip_categories.add("preview")
    skip_intervals = select_skip_intervals(payload, skip_categories=skip_categories)
    if not skip_intervals:
        output_path = copy_video_to_clean(video_path, clean_dir)
        fallback_command_file = clean_dir / f"{video_path.stem}.ffmpeg_commands.sh"
        print(f"Source video: {video_path}")
        print(f"Metadata: {metadata_path}")
        print("No supported skip intervals, copied without cuts.")
        print(f"Clean output: {output_path}")
        if run:
            cleanup_after_success(
                video_path,
                metadata_path,
                fallback_command_file,
                downloads_dir=downloads_dir,
                no_delete=debug_no_delete,
            )
        return output_path, None

    keep_intervals = invert_intervals(skip_intervals, duration)
    if not keep_intervals:
        raise ValueError(f"All content is marked to skip for {metadata_path}")

    ffmpeg_cmds, shell_lines, output_path, tmp_dir, concat_list_path = build_ffmpeg_commands(
        video_path=video_path,
        keep_intervals=keep_intervals,
        clean_dir=clean_dir,
    )

    command_file = clean_dir / f"{video_path.stem}.ffmpeg_commands.sh"
    command_script = "#!/usr/bin/env bash\nset -euo pipefail\n" + "\n".join(shell_lines) + "\n"
    command_file.write_text(command_script, encoding="utf-8")

    print(f"Source video: {video_path}")
    print(f"Metadata: {metadata_path}")
    print(f"Skip intervals selected: {len(skip_intervals)}")
    print(f"Keep intervals generated: {len(keep_intervals)}")
    print(f"Generated command file: {command_file}")

    if run:
        part_ext = video_path.suffix or ".mkv"
        part_paths = [tmp_dir / f"part_{idx:03d}{part_ext}" for idx in range(len(keep_intervals))]
        try:
            run_commands(
                ffmpeg_cmds,
                tmp_dir,
                concat_list_path,
                part_paths,
                no_delete=debug_no_delete,
            )
        except Exception:
            cleanup_failed_target_artifacts(
                output_path=output_path,
                command_file=command_file,
                no_delete=debug_no_delete,
            )
            raise
        print(f"Clean output: {output_path}")
        cleanup_after_success(
            video_path,
            metadata_path,
            command_file,
            downloads_dir=downloads_dir,
            no_delete=debug_no_delete,
        )
    else:
        print("Generated ffmpeg commands (not executed):")
        for line in shell_lines:
            print(line)

    return output_path, command_file


def run_clean_batch(
    input_source: str,
    downloads_dir: str = "downloads",
    clean_dir: str = "clean",
    run: bool = True,
    debug_no_delete: bool = False,
    skip_preview: bool = False,
) -> tuple[int, int]:
    downloads_dir_path = Path(downloads_dir)
    clean_dir_path = Path(clean_dir)
    if run and not debug_no_delete:
        sweep_clean_temp_artifacts(clean_dir_path)

    targets = resolve_inputs(input_source)
    failures = 0
    successes = 0

    for idx, target in enumerate(targets, start=1):
        print(f"[{idx}/{len(targets)}] Cleaning target: {target}")
        try:
            process_target(
                target,
                downloads_dir=downloads_dir_path,
                clean_dir=clean_dir_path,
                run=run,
                debug_no_delete=debug_no_delete,
                skip_preview=skip_preview,
            )
            successes += 1
        except Exception as exc:
            failures += 1
            print(f"Failed to process {target}: {exc}")

    print(f"Completed. Success: {successes}, Failed: {failures}")
    return successes, failures


def main() -> None:
    config = load_config()
    args = parse_args(
        default_downloads_dir=str(config.downloads_dir),
        default_clean_dir=str(config.clean_dir),
        default_debug_no_delete=config.debug,
    )
    successes, failures = run_clean_batch(
        input_source=args.input_source,
        downloads_dir=args.downloads_dir,
        clean_dir=args.clean_dir,
        run=args.run,
        debug_no_delete=args.debug_no_delete,
        skip_preview=args.skip_preview,
    )
    if failures and successes == 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
