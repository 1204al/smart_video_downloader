from __future__ import annotations

from pathlib import Path

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".webm", ".mov", ".m4v", ".avi", ".mka", ".mp3", ".wav"}


def is_url(value: str) -> bool:
    value = value.strip()
    return value.startswith(("http://", "https://"))


def is_video_path(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def resolve_text_lines(path: Path) -> list[str]:
    lines: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


def expand_input_source(input_source: str) -> list[str]:
    source = input_source.strip()
    if not source:
        raise ValueError("input_source is empty")

    if is_url(source):
        return [source]

    candidate = Path(source)
    if candidate.exists():
        if not candidate.is_file():
            raise ValueError(f"Input path is not a file: {candidate}")
        if is_video_path(candidate) or candidate.suffix.lower() == ".json":
            return [str(candidate)]
        try:
            lines = resolve_text_lines(candidate)
        except UnicodeDecodeError:
            return [str(candidate)]
        if lines:
            return lines
        return [str(candidate)]

    return [source]
