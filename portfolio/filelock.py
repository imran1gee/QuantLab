"""Tiny cross-platform file lock (Windows + Mac/Linux).

    handle = try_lock(path)      # None if someone else holds it
    unlock(handle)
    is_locked(path)              # True if someone else holds it
"""

import os

if os.name == "nt":
    import msvcrt

    def _acquire(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _release(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _acquire(f):
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _release(f):
        fcntl.flock(f, fcntl.LOCK_UN)


def try_lock(path):
    path = os.fspath(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    f = open(path, "a+")
    try:
        _acquire(f)
    except OSError:
        f.close()
        return None
    return f


def unlock(f):
    if f is None:
        return
    try:
        _release(f)
    finally:
        f.close()


def is_locked(path):
    f = try_lock(path)
    if f is None:
        return True
    unlock(f)
    return False
