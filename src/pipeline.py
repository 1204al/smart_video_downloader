from __future__ import annotations

from datetime import datetime, timezone
import logging

from steps.clean_step import run_clean_batch
from steps.download_step import run_download_batch
from steps.metadata_step import run_metadata_batch


class PipelineStageError(RuntimeError):
    pass


def _stage_result(successes: int, failures: int) -> dict:
    return {
        "successes": successes,
        "failures": failures,
    }


def run_pipeline(
    *,
    input_source: str,
    debug: bool,
    downloads_dir: str,
    clean_dir: str,
    logger: logging.Logger | None = None,
) -> dict:
    quality = "test" if debug else "fullhd"
    if logger:
        logger.info("Pipeline started input=%s quality=%s debug=%s", input_source, quality, debug)

    dl_success, dl_fail = run_download_batch(
        input_source=input_source,
        quality=quality,
        output_dir=downloads_dir,
        debug_no_delete=debug,
    )
    if dl_fail > 0:
        raise PipelineStageError(
            f"download stage failed (success={dl_success}, failed={dl_fail})"
        )

    md_success, md_fail = run_metadata_batch(
        input_source=input_source,
        output_dir=downloads_dir,
        downloads_dir=downloads_dir,
    )
    if md_fail > 0:
        raise PipelineStageError(
            f"metadata stage failed (success={md_success}, failed={md_fail})"
        )

    clean_success, clean_fail = run_clean_batch(
        input_source=input_source,
        downloads_dir=downloads_dir,
        clean_dir=clean_dir,
        run=True,
        debug_no_delete=debug,
        skip_preview=False,
    )
    if clean_fail > 0:
        raise PipelineStageError(
            f"clean stage failed (success={clean_success}, failed={clean_fail})"
        )

    result = {
        "input_source": input_source,
        "quality": quality,
        "debug": debug,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "stages": {
            "download": _stage_result(dl_success, dl_fail),
            "metadata": _stage_result(md_success, md_fail),
            "clean": _stage_result(clean_success, clean_fail),
        },
    }
    if logger:
        logger.info("Pipeline done input=%s", input_source)
    return result
