from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import urlopen

import yt_dlp

from config import load_config
from input_sources import VIDEO_EXTENSIONS

TEST_VIDEO_URL = "https://www.youtube.com/watch?v=pLtHyLlLt4Y"
SPONSORBLOCK_ENDPOINT = "https://sponsor.ajay.app/api/skipSegments"
CATEGORIES = [
    "sponsor",
    "selfpromo",
    "interaction",
    "intro",
    "outro",
    "preview",
    "music_offtopic",
    "filler",
    "poi_highlight",
    "chapter",
]


def is_url(value: str) -> bool:
    value = value.strip()
    return value.startswith(("http://", "https://"))


def is_local_video_file(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def resolve_inputs(input_source: str) -> list[str]:
    candidate = Path(input_source)
    if is_url(input_source):
        return [input_source.strip()]
    if candidate.exists():
        if not candidate.is_file():
            raise ValueError(f"Input path is not a file: {candidate}")

        if is_local_video_file(candidate):
            return [str(candidate)]

        entries = []
        for line in candidate.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            entries.append(stripped)
        if not entries:
            raise ValueError(f"Input file is empty: {candidate}")
        return entries
    return [input_source.strip()]


def to_youtube_url(value: str) -> str:
    value = value.strip()
    if is_url(value):
        return value
    return f"https://www.youtube.com/watch?v={value}"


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


def sanitize_stem(value: str) -> str:
    # Keep filenames portable/safe when title fallback is used.
    return re.sub(r'[\\/:*?"<>|]+', "_", value).strip()


def find_download_stem(video_id: str, downloads_dir: Path) -> str | None:
    if not downloads_dir.exists() or not downloads_dir.is_dir():
        return None

    marker = f"[{video_id}]"
    candidates = [
        path
        for path in downloads_dir.iterdir()
        if path.is_file() and marker in path.name and path.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime).stem


def fallback_stem_from_title(target: str, video_id: str) -> str:
    url = to_youtube_url(target)
    probe_opts = {
        "skip_download": True,
        "quiet": True,
        "ignoreerrors": True,
    }
    try:
        with yt_dlp.YoutubeDL(probe_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception:
        return video_id
    title = info.get("title")
    if title:
        return sanitize_stem(f"{title} [{video_id}]")
    return video_id


def resolve_metadata_stem(target: str, video_id: str, downloads_dir: Path) -> str:
    downloaded_stem = find_download_stem(video_id, downloads_dir)
    if downloaded_stem:
        return downloaded_stem
    return fallback_stem_from_title(target, video_id)


def parse_args(
    *,
    default_output_dir: str,
    default_downloads_dir: str,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download SponsorBlock metadata for one video or many from a file."
    )
    parser.add_argument(
        "input_source",
        nargs="?",
        default=TEST_VIDEO_URL,
        help=(
            "YouTube URL/video ID, local video file path, or path to a file "
            f"with one URL/ID/path per line (default: {TEST_VIDEO_URL})"
        ),
    )
    parser.add_argument(
        "--output-dir",
        default=default_output_dir,
        help="Directory where metadata JSON will be saved.",
    )
    parser.add_argument(
        "--downloads-dir",
        default=default_downloads_dir,
        help=(
            "Directory with downloaded videos; used to match metadata filename to video filename. "
            "Default: DOWNLOADS_DIR from env (or downloads)."
        ),
    )
    return parser.parse_args()


def fetch_sponsorblock_segments(video_id: str) -> list[dict]:
    query = urlencode({"videoID": video_id, "category": CATEGORIES}, doseq=True)
    url = f"{SPONSORBLOCK_ENDPOINT}?{query}"

    try:
        with urlopen(url, timeout=30) as response:
            data = response.read().decode("utf-8")
            return json.loads(data)
    except HTTPError as exc:
        if exc.code == 404:
            return []
        raise RuntimeError(f"SponsorBlock API HTTP error: {exc.code}") from exc
    except URLError as exc:
        raise RuntimeError(f"Network error while contacting SponsorBlock: {exc}") from exc


def write_empty_metadata_for_local_video(local_video: Path, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{local_video.stem}.sponsorblock.json"

    payload = {
        "video_id": local_video.stem,
        "segment_count": 0,
        "segments": [],
        "source": "local_file",
    }
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output_path


def run_metadata_batch(
    input_source: str,
    output_dir: str = "downloads",
    downloads_dir: str | None = None,
) -> tuple[int, int]:
    output_dir_path = Path(output_dir)
    downloads_dir_path = Path(downloads_dir) if downloads_dir else output_dir_path
    output_dir_path.mkdir(parents=True, exist_ok=True)

    targets = resolve_inputs(input_source)
    failures = 0
    successes = 0

    for idx, target in enumerate(targets, start=1):
        print(f"[{idx}/{len(targets)}] Metadata: {target}")
        try:
            target_path = Path(target)
            if target_path.exists() and target_path.is_file() and is_local_video_file(target_path):
                output_path = write_empty_metadata_for_local_video(target_path, output_dir_path)
                print(f"Saved empty metadata for local file: {output_path}")
                successes += 1
                continue

            video_id = extract_video_id(target)
            segments = fetch_sponsorblock_segments(video_id)
            metadata_stem = resolve_metadata_stem(target, video_id, downloads_dir_path)
            output_path = output_dir_path / f"{metadata_stem}.sponsorblock.json"

            payload = {
                "video_id": video_id,
                "segment_count": len(segments),
                "segments": segments,
            }
            output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

            print(f"Saved metadata: {output_path}")
            print(f"Segments found: {len(segments)}")
            successes += 1
        except Exception as exc:
            failures += 1
            print(f"Failed to process {target}: {exc}")

    print(f"Completed. Success: {successes}, Failed: {failures}")
    return successes, failures


def main() -> None:
    config = load_config()
    args = parse_args(
        default_output_dir=str(config.downloads_dir),
        default_downloads_dir=str(config.downloads_dir),
    )
    successes, failures = run_metadata_batch(
        input_source=args.input_source,
        output_dir=args.output_dir,
        downloads_dir=args.downloads_dir,
    )
    if failures and successes == 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
