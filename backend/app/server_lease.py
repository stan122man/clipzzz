"""An OS-held lease prevents two background workers serving the same library.

The file is intentionally retained: deleting a locked inode permits a second lock
on Unix. The operating system releases the lock even if the process crashes.
"""
import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def library_server_lease(database: Path):
    path = database.resolve().with_suffix(database.suffix + '.server.lock')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        try:
            if path.stat().st_size == 0:
                handle.write(b'0')
                handle.flush()
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError('This Clipzzz library already has a running server. Reopen the existing app instead of starting another port.') from error
        try:
            yield
        finally:
            try:
                handle.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
