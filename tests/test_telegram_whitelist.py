from __future__ import annotations

from pathlib import Path

from telegram_whitelist import load_whitelist


def test_empty_whitelist_file_allows_all(tmp_path: Path) -> None:
    path = tmp_path / "telegram_whitelist.txt"
    path.write_text("# comment only\n\n", encoding="utf-8")

    whitelist = load_whitelist(path)

    assert whitelist.allow_all is True
    assert whitelist.is_allowed(1, "someone") is True


def test_whitelist_entries_restrict_access(tmp_path: Path) -> None:
    path = tmp_path / "telegram_whitelist.txt"
    path.write_text("168702783\n@my_user\n", encoding="utf-8")

    whitelist = load_whitelist(path)

    assert whitelist.allow_all is False
    assert whitelist.is_allowed(168702783, None) is True
    assert whitelist.is_allowed(None, "my_user") is True
    assert whitelist.is_allowed(42, "other") is False
