from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TelegramWhitelist:
    user_ids: set[int]
    usernames: set[str]
    allow_all: bool = False

    def is_allowed(self, user_id: int | None, username: str | None) -> bool:
        if self.allow_all:
            return True
        if user_id is not None and user_id in self.user_ids:
            return True
        if username:
            normalized = username.strip().lstrip("@").lower()
            if normalized and normalized in self.usernames:
                return True
        return False


def load_whitelist(path: Path) -> TelegramWhitelist:
    user_ids: set[int] = set()
    usernames: set[str] = set()
    allow_all = False

    if not path.exists():
        return TelegramWhitelist(user_ids=user_ids, usernames=usernames, allow_all=True)

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        if line.isdigit():
            user_ids.add(int(line))
            continue

        usernames.add(line.lstrip("@").lower())

    if not user_ids and not usernames:
        allow_all = True

    return TelegramWhitelist(user_ids=user_ids, usernames=usernames, allow_all=allow_all)
