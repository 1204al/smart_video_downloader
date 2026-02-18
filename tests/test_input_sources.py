from __future__ import annotations

from pathlib import Path

import pytest

from input_sources import expand_input_source


def test_expand_input_source_reads_list_file(tmp_path: Path) -> None:
    links_file = tmp_path / "links.txt"
    links_file.write_text(
        "\n".join(
            [
                "# comment",
                "https://www.youtube.com/watch?v=pLtHyLlLt4Y",
                "https://www.youtube.com/watch?v=Mb6H7trzMfI",
                "",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    expanded = expand_input_source(str(links_file))

    assert expanded == [
        "https://www.youtube.com/watch?v=pLtHyLlLt4Y",
        "https://www.youtube.com/watch?v=Mb6H7trzMfI",
    ]


def test_expand_input_source_keeps_video_path(tmp_path: Path) -> None:
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"0")

    expanded = expand_input_source(str(video))

    assert expanded == [str(video)]


def test_expand_input_source_rejects_empty_value() -> None:
    with pytest.raises(ValueError, match="input_source is empty"):
        expand_input_source("   ")
