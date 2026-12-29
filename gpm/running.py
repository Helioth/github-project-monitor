"""One collection at a time, and its progress for whoever watches: the window or a second collection."""

import contextlib
import fcntl
import json
import threading
import time

from . import config

PATIENCE = 2  # seconds: someone may just be looking whether a collection is running
BUSY = "A collection is running. Try again when it is finished."


def lock_file():
    return config.state_folder() / "collection.lock"


def progress_file():
    return config.state_folder() / "progress.json"


def spent_file():
    return config.state_folder() / "spent.json"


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
    """Who looks also removes what a killed collection has told: it could be taken for what the next one tells."""
    with contextlib.suppress(OSError), open(lock_file(), "a") as file:  # to write: a network drive asks for it
        if not _take(file, 0):
            return True
        _forget_progress()
    return False


def progress():
    """What the present collection tells (see Progress), or None if there is none."""
    found = config.read_json(progress_file())
    return found if found and is_running() else None


def recall_spent(paces):
    """GitHub counts what it did in the last minute for a former collection, or for another program of this one."""
    with contextlib.suppress(TypeError, ValueError):  # a file that somebody changed
        for pace, spent in zip(paces, config.read_json(spent_file()).get("spent", [])):
            pace.add(spent)


def keep_spent(paces):
    recall_spent(paces)  # what others have written meanwhile
    with contextlib.suppress(OSError):
        config.write(spent_file(), json.dumps({"spent": [list(pace.spent) for pace in paces]}))


class Progress:
    """How far a collection is. Its share, from 0 to 1, grows at each answer of GitHub and never goes back.

    It is None until the quantity of work is known. Each step has a part of it, given when it begins: several threads
    read at the same time.
    """

    def __init__(self, started=None):
        self.told = {"started": started, "share": None, "what": "", "done": 0, "total": 0, "written": [], "until": 0}
        self.free, self.left = 1, 0  # the share that no step has yet, for what is left to do
        self.lock, self.mine = threading.Lock(), threading.local()

    def plan(self, what, total, left):
        """What is read from now on, of how many repositories, and in about how many requests to the end."""
        with self.lock:
            self.left = left
            self._tell(what=what, done=0, total=total, share=self.told["share"] or 0)

    @contextlib.contextmanager
    def step(self, expected=1):
        """In the thread that reads. It may need more requests than expected, or fewer."""
        with self.lock:
            size = self.free * expected / max(self.left, expected, 1)
            self.free, self.left = self.free - size, self.left - expected
        self.mine.size, self.mine.expected, self.mine.answers, self.mine.gone = size, expected, 0, 0
        try:
            yield
        finally:
            self._advance(1)
            self.mine.size = 0

    def answered(self):
        """There may be more answers than expected: each one then goes a part of the way that its step has left."""
        if getattr(self.mine, "size", 0):
            self.mine.answers += 1
            self._advance(self.mine.answers / max(self.mine.expected, self.mine.answers + 1))

    def _advance(self, gone):
        """``gone`` is a share of the present step."""
        with self.lock:
            self._tell(share=min(1, self.told["share"] + self.mine.size * (gone - self.mine.gone)))
            self.mine.gone = gone

    def paused(self, seconds):
        """GitHub allows nothing more for so long. This is told when it lasts: the bar does not move meanwhile."""
        until = time.time() + seconds
        with self.lock:
            if seconds > 2 and abs(until - self.told["until"]) > 1:
                self._tell(until=until)

    def written(self, repository, done=1):
        """The figures of a repository can be shown."""
        with self.lock:
            self._tell(written=[*self.told["written"], repository], done=self.told["done"] + done)

    def end(self):
        with self.lock:
            self._tell(share=1)

    def tell(self):
        """That it has begun."""
        with self.lock:
            self._tell()

    def _tell(self, **news):
        self.told.update(news)
        if self.told["started"]:  # a real collection, that others may watch
            with contextlib.suppress(OSError):
                config.write(progress_file(), json.dumps(self.told))
