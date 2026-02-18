from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess

import yt_dlp

from config import load_config
from input_sources import VIDEO_EXTENSIONS

TEST_VIDEO_URL = "https://www.youtube.com/watch?v=pLtHyLlLt4Y"
SUBTITLE_EXTENSIONS = {".vtt", ".srt", ".ass", ".ssa", ".ttml", ".lrc"}
THUMBNAIL_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
LANGUAGE_NAMES = {"en": "English", "uk": "Ukrainian", "pl": "Polish", "und": "Unknown"}
ISO639_2 = {"en": "eng", "uk": "ukr", "pl": "pol", "und": "und"}
PREFERRED_SUBTITLE_LANGS = ["en", "en-US", "uk", "pl"]


def build_format_selector(quality_mode: str) -> str:
    if quality_mode == "test":
        video = "worstvideo*"
        audio = "worstaudio"
        fallback = "worst"
    else:
        # Production default: prefer Full HD (1080p) and gracefully fall back.
        video = "bestvideo*[height<=1080]"
        audio = "bestaudio"
        fallback = "best[height<=1080]/best"

    return (
        f"{video}+{audio}[language=en]+{audio}[language=uk]+{audio}[language=pl]/"
        f"{video}+{audio}[language=en]/"
        f"{video}+{audio}/"
        f"{fallback}"
    )


def parse_args(
    *,
    default_output_dir: str,
    default_debug_no_delete: bool,
    default_quality: str,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Download YouTube videos with preferred languages "
            "(English, Ukrainian, Polish) or ingest a local video file."
        )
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
        "--quality",
        choices=["test", "fullhd"],
        default=default_quality,
        help=(
            "test=lowest quality, fullhd=prefer 1080p or best available up to 1080p."
        ),
    )
    parser.add_argument(
        "--output-dir",
        default=default_output_dir,
        help="Directory where downloaded files will be saved.",
    )
    parser.add_argument(
        "--debug-no-delete",
        "--debug",
        dest="debug_no_delete",
        action="store_true",
        default=default_debug_no_delete,
        help="Debug mode: do not delete sidecar subtitle/thumbnail files.",
    )
    return parser.parse_args()


def is_url(value: str) -> bool:
    value = value.strip()
    return value.startswith(("http://", "https://"))


def is_local_video_path(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def resolve_inputs(input_source: str) -> list[str]:
    candidate = Path(input_source)
    if is_url(input_source):
        return [input_source.strip()]

    if candidate.exists():
        if not candidate.is_file():
            raise ValueError(f"Input path is not a file: {candidate}")

        if is_local_video_path(candidate):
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


def base_lang(lang: str) -> str:
    return lang.split("-")[0].lower()


def select_subtitle_languages(info: dict) -> list[str]:
    subtitles = list((info.get("subtitles") or {}).keys())
    autos = list((info.get("automatic_captions") or {}).keys())

    # Prefer manually provided subtitles, then automatic captions.
    available = [lang for lang in subtitles if "live_chat" not in lang]
    auto_available = [lang for lang in autos if "live_chat" not in lang]

    selected: list[str] = []
    selected_bases: set[str] = set()
    for preferred in PREFERRED_SUBTITLE_LANGS:
        pref_base = base_lang(preferred)
        if pref_base in selected_bases:
            continue
        for candidate in available:
            if base_lang(candidate) == pref_base and candidate not in selected:
                selected.append(candidate)
                selected_bases.add(pref_base)
                break
        else:
            for candidate in auto_available:
                if base_lang(candidate) == pref_base and candidate not in selected:
                    selected.append(candidate)
                    selected_bases.add(pref_base)
                    break

    if selected:
        return selected

    # Fallback: if preferred languages are missing, use what exists.
    # We cap to 3 tracks to avoid requesting hundreds of auto-generated variants.
    fallback_pool = available or auto_available
    fallback_sorted = sorted(fallback_pool, key=lambda lang: ("-" in lang, lang))
    deduped: list[str] = []
    seen_bases: set[str] = set()
    for candidate in fallback_sorted:
        normalized = base_lang(candidate)
        if normalized not in seen_bases:
            deduped.append(candidate)
            seen_bases.add(normalized)
        if len(deduped) >= 3:
            break
    return deduped


def find_output_file(output_dir: Path, video_id: str) -> Path | None:
    marker = f"[{video_id}]"
    candidates = [
        path
        for path in output_dir.iterdir()
        if path.is_file() and marker in path.name and path.suffix.lower() == ".mkv"
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def track_title(lang: str) -> str:
    return LANGUAGE_NAMES.get(base_lang(lang), lang.upper())


def track_iso639_2(lang: str) -> str:
    return ISO639_2.get(base_lang(lang), base_lang(lang) or "und")


def probe_streams(media_file: Path) -> list[dict]:
    probe_cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_streams",
        "-of",
        "json",
        str(media_file),
    ]
    result = subprocess.run(
        probe_cmd,
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(result.stdout or "{}")
    return payload.get("streams") or []


def is_cover_stream(stream: dict) -> bool:
    disposition = stream.get("disposition") or {}
    if disposition.get("attached_pic") == 1:
        return True
    if stream.get("codec_type") != "video":
        return False
    if stream.get("codec_name") != "mjpeg":
        return False
    tags = stream.get("tags") or {}
    marker_values = (
        str(tags.get("title") or "").lower(),
        str(tags.get("filename") or "").lower(),
        str(tags.get("mimetype") or "").lower(),
    )
    return "cover" in marker_values[0] or "cover" in marker_values[1] or "image/" in marker_values[2]


def build_cover_attachment(thumbnail_file: Path, media_file: Path) -> Path:
    cover_file = media_file.with_suffix(".cover.jpg")
    convert_cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(thumbnail_file),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(cover_file),
    ]
    subprocess.run(convert_cmd, check=True)
    return cover_file


def tag_streams(
    media_file: Path,
    audio_langs: list[str],
    subtitle_langs: list[str],
    thumbnail_file: Path | None = None,
) -> None:
    if not media_file.exists():
        return

    input_streams = probe_streams(media_file)
    ffmpeg_cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(media_file)]
    cover_attachment_file: Path | None = None
    if thumbnail_file and thumbnail_file.exists():
        cover_attachment_file = build_cover_attachment(thumbnail_file, media_file)

    kept_indexes = [
        int(stream.get("index", -1))
        for stream in input_streams
        if int(stream.get("index", -1)) >= 0 and not (cover_attachment_file and is_cover_stream(stream))
    ]
    for idx in kept_indexes:
        ffmpeg_cmd.extend(["-map", f"0:{idx}"])
    ffmpeg_cmd.extend(["-c", "copy"])
    if cover_attachment_file:
        attachment_index = sum(
            1
            for stream in input_streams
            if int(stream.get("index", -1)) in kept_indexes and stream.get("codec_type") == "attachment"
        )
        ffmpeg_cmd.extend(["-attach", str(cover_attachment_file)])
        ffmpeg_cmd.extend([f"-metadata:s:t:{attachment_index}", "mimetype=image/jpeg"])
        ffmpeg_cmd.extend([f"-metadata:s:t:{attachment_index}", "filename=cover.jpg"])
        ffmpeg_cmd.extend([f"-metadata:s:t:{attachment_index}", "title=Cover"])

    for idx, lang in enumerate(audio_langs):
        ffmpeg_cmd.extend([f"-metadata:s:a:{idx}", f"language={track_iso639_2(lang)}"])
        ffmpeg_cmd.extend([f"-metadata:s:a:{idx}", f"title={track_title(lang)}"])

    for idx, lang in enumerate(subtitle_langs):
        ffmpeg_cmd.extend([f"-metadata:s:s:{idx}", f"language={track_iso639_2(lang)}"])
        ffmpeg_cmd.extend([f"-metadata:s:s:{idx}", f"title={track_title(lang)}"])

    temp_output = media_file.with_suffix(".tagged.mkv")
    ffmpeg_cmd.append(str(temp_output))
    try:
        subprocess.run(ffmpeg_cmd, check=True)
        temp_output.replace(media_file)
    finally:
        if cover_attachment_file and cover_attachment_file.exists():
            cover_attachment_file.unlink(missing_ok=True)


def cleanup_sidecar_subtitles(output_dir: Path, video_id: str, no_delete: bool = False) -> None:
    marker = f"[{video_id}]"
    for path in output_dir.iterdir():
        if (
            path.is_file()
            and marker in path.name
            and path.suffix.lower() in SUBTITLE_EXTENSIONS
        ):
            if no_delete:
                print(f"[debug-no-delete] Would remove subtitle sidecar: {path}")
            else:
                path.unlink(missing_ok=True)


def cleanup_sidecar_thumbnail(thumbnail_file: Path | None, no_delete: bool = False) -> None:
    if thumbnail_file and thumbnail_file.exists():
        if no_delete:
            print(f"[debug-no-delete] Would remove thumbnail sidecar: {thumbnail_file}")
        else:
            thumbnail_file.unlink(missing_ok=True)


def find_thumbnail_file(output_dir: Path, video_id: str) -> Path | None:
    marker = f"[{video_id}]"
    candidates = [
        path
        for path in output_dir.iterdir()
        if (
            path.is_file()
            and marker in path.name
            and path.suffix.lower() in THUMBNAIL_EXTENSIONS
            and not path.name.endswith(".part")
        )
    ]
    if not candidates:
        return None
    # Prefer largest sidecar image as a practical proxy for the best quality.
    return max(candidates, key=lambda p: p.stat().st_size)


def collect_audio_langs(info: dict) -> list[str]:
    audio_langs: list[str] = []
    for fmt in info.get("requested_formats") or []:
        if fmt.get("acodec") in (None, "none"):
            continue
        lang = fmt.get("language") or "und"
        normalized = base_lang(lang)
        if normalized not in audio_langs:
            audio_langs.append(normalized)
    return audio_langs


def collect_subtitle_langs(info: dict) -> list[str]:
    subtitle_langs: list[str] = []
    for lang, sub in (info.get("requested_subtitles") or {}).items():
        if sub and sub.get("filepath"):
            normalized = base_lang(lang)
            if normalized not in subtitle_langs:
                subtitle_langs.append(normalized)
    return subtitle_langs


def copy_local_video_to_output(local_video_path: Path, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)

    destination = output_dir / local_video_path.name
    if local_video_path.resolve() == destination.resolve():
        return destination

    if destination.exists():
        return destination

    shutil.copy2(local_video_path, destination)
    return destination


def download_one(target_input: str, args: argparse.Namespace, output_dir: Path) -> bool:
    local_candidate = Path(target_input)
    if local_candidate.exists() and local_candidate.is_file() and is_local_video_path(local_candidate):
        copied_path = copy_local_video_to_output(local_candidate, output_dir)
        print(f"Ingested local video: {local_candidate} -> {copied_path}")
        return True

    target = to_youtube_url(target_input)

    probe_opts = {
        "format": build_format_selector(args.quality),
        "skip_download": True,
        "quiet": True,
        "ignoreerrors": True,
    }
    with yt_dlp.YoutubeDL(probe_opts) as ydl:
        probe_info = ydl.extract_info(target, download=False) or {}

    subtitle_langs_to_download = select_subtitle_languages(probe_info)

    ydl_opts = {
        "format": build_format_selector(args.quality),
        "outtmpl": str(output_dir / "%(title)s [%(id)s].%(ext)s"),
        "merge_output_format": "mkv",
        "writethumbnail": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": subtitle_langs_to_download,
        "audio_multistreams": True,
        "ignoreerrors": True,
        "compat_opts": ["no-keep-subs"],
        "convertsubtitles": "srt",
        "postprocessors": [
            {"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"},
            {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False},
            {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True},
        ],
        "noprogress": False,
        "quiet": False,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(target, download=True)

    if not isinstance(info, dict):
        return False

    video_id = info.get("id")
    if not video_id:
        return False

    cleanup_sidecar_subtitles(output_dir, video_id, no_delete=args.debug_no_delete)
    audio_langs = collect_audio_langs(info)
    subtitle_langs = collect_subtitle_langs(info)
    output_file = find_output_file(output_dir, video_id)
    thumbnail_file = find_thumbnail_file(output_dir, video_id)
    if output_file:
        tag_streams(output_file, audio_langs, subtitle_langs, thumbnail_file=thumbnail_file)
        cleanup_sidecar_thumbnail(thumbnail_file, no_delete=args.debug_no_delete)
    return True


def run_download_batch(
    input_source: str,
    quality: str = "fullhd",
    output_dir: str = "downloads",
    debug_no_delete: bool = False,
) -> tuple[int, int]:
    output_dir_path = Path(output_dir)
    output_dir_path.mkdir(parents=True, exist_ok=True)

    args = argparse.Namespace(
        input_source=input_source,
        quality=quality,
        output_dir=output_dir,
        debug_no_delete=debug_no_delete,
    )

    targets = resolve_inputs(input_source)
    failures = 0
    successes = 0

    for idx, target in enumerate(targets, start=1):
        print(f"[{idx}/{len(targets)}] Downloading: {target}")
        try:
            ok = download_one(target, args, output_dir_path)
            if not ok:
                failures += 1
                print(f"Failed to process: {target}")
            else:
                successes += 1
        except Exception as exc:
            failures += 1
            print(f"Failed to process {target}: {exc}")

    print(f"Completed. Success: {successes}, Failed: {failures}")
    return successes, failures


def main() -> None:
    config = load_config()
    default_quality = "test" if config.debug else "fullhd"
    args = parse_args(
        default_output_dir=str(config.downloads_dir),
        default_debug_no_delete=config.debug,
        default_quality=default_quality,
    )
    successes, failures = run_download_batch(
        input_source=args.input_source,
        quality=args.quality,
        output_dir=args.output_dir,
        debug_no_delete=args.debug_no_delete,
    )
    if failures and successes == 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
