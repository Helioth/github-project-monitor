"""One collection at a time, and its progress for whoever watches: the window or a second collection."""

import contextlib
import fcntl
import json
import os
import time

from . import config

PATIENCE = 2  # seconds: someone may just be looking whether a collection is running


def lock_file():
    return config.state_folder() / "collection.lock"


def progress_file():
    return config.state_folder() / "progress.json"


@contextlib.contextmanager
def exclusive(path):
    """Waits for its turn. The lock disappears with the process, even if it is killed."""
    config.make_folder(path.parent)
    with open(path, "a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def collection(patience=PATIENCE):
    """Yields whether this process may collect: False if another one already does."""
    path = lock_file()
    config.make_folder(path.parent)
    with open(path, "a") as file:
        mine = _take(file, patience)
        try:
            yield mine
        finally:
            if mine:
                with contextlib.suppress(OSError):
                    progress_file().unlink()


def _take(file, patience):
    end = time.monotonic() + patience
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)


def is_running():
    try:
        with open(lock_file()) as file:
            return not _take(file, 0)
    except FileNotFoundError:
        return False


def report(done, total, name):
    """Tells how far the collection is."""
    with contextlib.suppress(OSError):
        config.write(progress_file(), json.dumps({"done": done, "total": total, "name": name, "pid": os.getpid()}))


def progress():
    """How far the present collection is, or None if there is none."""
    found = config.read_json(progress_file())
    return found if found and is_running() else None
