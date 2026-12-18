from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":
    import msvcrt

    def _lock(descriptor: int, blocking: bool) -> bool:
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        try:
            msvcrt.locking(descriptor, mode, 1)
        except OSError as exc:
            if not blocking and exc.errno == errno.EACCES:
                return False
            raise
        return True
else:
    import fcntl

    def _lock(descriptor: int, blocking: bool) -> bool:
        mode = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(descriptor, mode)
        except BlockingIOError:
            if not blocking:
                return False
            raise
        return True


@contextmanager
def command_event_lock(event_file: Path, *, blocking: bool) -> Iterator[bool]:
    # The lock must stay on the same file while the inbox is replaced or removed.
    lock_file = event_file.with_name(f".{event_file.name}.lock")
    descriptor = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        yield _lock(descriptor, blocking)
    finally:
        os.close(descriptor)
