from __future__ import annotations

import argparse
import json

from config import load_config
from pipeline import run_pipeline
from steps.download_step import TEST_VIDEO_URL


def parse_args(default_downloads_dir: str, default_clean_dir: str, default_debug: bool) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run download -> metadata -> clean pipeline")
    parser.add_argument(
        "input_source",
        nargs="?",
        default=TEST_VIDEO_URL,
        help="YouTube URL/ID, local video path, or list file path",
    )
    parser.add_argument("--downloads-dir", default=default_downloads_dir)
    parser.add_argument("--clean-dir", default=default_clean_dir)
    parser.add_argument(
        "--debug",
        action="store_true",
        default=default_debug,
        help="Enable debug mode (no-delete + lighter quality)",
    )
    return parser.parse_args()


def main() -> None:
    config = load_config()
    args = parse_args(
        default_downloads_dir=str(config.downloads_dir),
        default_clean_dir=str(config.clean_dir),
        default_debug=config.debug,
    )

    try:
        result = run_pipeline(
            input_source=args.input_source,
            debug=args.debug,
            downloads_dir=args.downloads_dir,
            clean_dir=args.clean_dir,
            logger=None,
        )
    except Exception as exc:
        print(f"Pipeline failed: {exc}")
        raise SystemExit(1) from exc

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
