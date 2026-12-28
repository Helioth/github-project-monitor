"""One collection at a time, and its progress for whoever watches: the window or a second collection."""

import contextlib
import fcntl
import json
import time

from . import config

PATIENCE = 2  # seconds: someone may just be looking whether a collection is running
BUSY = "A collection is running. Try again when it is finished."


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
            if mine:
                _forget_progress()  # of a collection that was killed
            yield mine
        finally:
            if mine:
                _forget_progress()


def _forget_progress():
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


def progress():
    """What the present collection tells (see Progress), or None if there is none."""
    found = config.read_json(progress_file())
    return found if found and is_running() else None


class Progress:
    """How far a collection is. Its share, from 0 to 1, grows at each answer of GitHub and never goes back.

    It is None until the quantity of work is known. When this quantity changes, only what is left is shared out again.
    """

    def __init__(self, started=None):
        self.told = {"started": started, "share": None, "name": "", "repository": None, "position": 0, "total": 0}
        self.start = self.size = self.answers = 0  # the present part: where it starts, its size, its answers
        self.left = self.expected = 1

    def plan(self, left):
        """How many requests are needed from now on, more or less."""
        self.left = left

    def begin(self, weight, expected=1, **what):
        """The next part of the work: its weight and its answers, in requests, and what it is."""
        self.start += self.size
        self.size = (1 - self.start) * weight / max(self.left, weight, 1)
        self.left, self.expected, self.answers = self.left - weight, expected, 0
        self.told.update(what)
        self._advance()

    def end(self):
        self.start, self.size = 1, 0
        self._advance()

    def answered(self):
        """There may be more answers than expected: each one then goes a part of the way that is left."""
        self.answers += 1
        if self.told["name"]:
            self._advance()

    def _advance(self):
        self.told["share"] = self.start + self.size * self.answers / max(self.expected, self.answers + 1)
        self.tell()

    def tell(self):
        if self.told["started"]:  # a real collection, that others may watch
            with contextlib.suppress(OSError):
                config.write(progress_file(), json.dumps(self.told))
