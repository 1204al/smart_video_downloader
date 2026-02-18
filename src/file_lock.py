from __future__ import annotations

import fcntl
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def file_lock(path: Path, non_blocking: bool = False) -> Iterator[object]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = path.open("a+", encoding="utf-8")
    lock_flags = fcntl.LOCK_EX
    if non_blocking:
        lock_flags |= fcntl.LOCK_NB

    try:
        fcntl.flock(lock_fd.fileno(), lock_flags)
        yield lock_fd
    finally:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fd.close()
