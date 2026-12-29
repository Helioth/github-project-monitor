"""Opening the history as it is found: new, old, missing or damaged. The daily copies that can replace it.

A damaged history is never repaired: the last good copy takes its place, and the next collection reads again on
GitHub what is missing since then.
"""

import contextlib
import os
import shutil
import sqlite3
from datetime import date, timedelta

from . import config, figures, legacy, running, words
from .store import Damaged, Store, TooRecent, is_damaged, utc_now

FOLDER = "backups"
WEEK = timedelta(days=7)
NOT_THE_FILE = TooRecent, sqlite3.OperationalError, OSError  # it is busy, out of reach, the disk is full…


def open_history(path=None, thorough=False):
    """Opens the history, whatever its state. Who finds it damaged replaces it; the others wait for the end of it.

    With ``thorough``, it is also read as the window does, to find what SQLite does not see.
    """
    path = path or config.history_file()
    config.make_folder(path.parent)
    with _alone(path):
        found = None
        try:
            if path.exists() and path.stat().st_size:
                return _open(path, thorough)
        except NOT_THE_FILE:
            raise
        except Exception as error:
            found = error
        _replace(path, found)
        return Store(path)


def _alone(path):
    return running.exclusive(path.with_suffix(".lock"))


def _open(path, thorough):
    store = Store(path, create=False)
    try:
        if thorough:
            for row in store.repositories():
                figures.read(store, row)
        return store
    except BaseException:
        store.close()
        raise


def _replace(path, error):
    """Another history takes the place of one that is missing, or that cannot be used: ``error`` tells why.

    Everything is ready, and what the window must say is written in it, before anything is moved.
    """
    with config.workplace(path.parent) as folder:
        copy = _last_good_copy(path, folder)
        if error and not copy and not is_damaged(error):
            return  # SQLite finds nothing wrong, and copies do not help: this program may be what is wrong
        kept = path.with_name(f"{path.stem}-damaged-{utc_now():%Y%m%d-%H%M%S}{path.suffix}")
        ready, notes = folder / "new.sqlite3", []
        lost = "damaged" if error else "missing" if copies(path) else ""  # or there was none yet
        if copy:
            day, ready = copy
            notes.append(
                f"The history was {lost}: the copy of {words.day(day)} took its place."
                " The next collection reads again what is missing since then (of the traffic, the last 14 days)."
            )
        elif lost:
            notes.append(f"The history was {lost}, and there is no good copy of it.")
        if not copy and config.OLD_HISTORY.exists():
            notes.append(legacy.take_over(config.OLD_HISTORY, ready, folder))
        elif not copy and lost:
            notes.append("A new one was started.")
        if error:
            shutil.copyfile(path, folder / kept.name)
            notes.append(f"The damaged file is kept: {kept}")
        with contextlib.closing(Store(ready)) as new:
            with new.writing():
                if notes:
                    new.add_note(" ".join(notes))
            new.connection.execute("PRAGMA journal_mode = DELETE")  # one file, that can be moved: or the disk is full
        if error:
            os.replace(folder / kept.name, kept)
        for suffix in "-journal", "-wal", "-shm":  # SQLite would add what they hold to the new file
            with contextlib.suppress(FileNotFoundError):
                os.replace(f"{path}{suffix}", f"{kept}{suffix}")
        os.replace(ready, path)


def damaged_files(path):
    """Those whose place was taken, which are kept until the user deletes them."""
    return sorted(path.parent.glob(f"{path.stem}-damaged-*{path.suffix}"))


# ---------------------------------------------------------------------------- copies


def copies(path):
    """The daily copies, as (day, file), the last one first."""
    found = []
    for file in (path.parent / FOLDER).glob("history-*.sqlite3"):
        with contextlib.suppress(ValueError):
            found.append((date.fromisoformat(file.stem[len("history-") :]), file))
    return sorted(found, reverse=True)


def _last_good_copy(path, folder):
    """(day, file ready to be used in ``folder``) of the last copy that can be read, or None."""
    for day, file in copies(path):
        ready = folder / file.name
        shutil.copyfile(file, ready)
        try:
            _open(ready, thorough=True).close()
            return day, ready
        except NOT_THE_FILE:
            raise
        except Exception:  # whatever is wrong with this one, an older one may be good
            continue
    return None


def make_copy(store, today):
    """Copies the history, once a day. Only a copy that was read again is kept, and then the old ones are removed."""
    with _alone(store.path):
        known = dict(copies(store.path))
        if today in known:
            return
        with config.workplace(store.path.parent) as folder:
            ready = folder / f"history-{today}.sqlite3"
            store.copy_to(ready)
            try:
                _open(ready, thorough=True).close()
            except NOT_THE_FILE:
                raise
            except Exception as error:
                raise Damaged("the copy cannot be read again") from error
            config.make_folder(store.path.parent / FOLDER)
            os.replace(ready, store.path.parent / FOLDER / ready.name)
    # Two are useful: the last one, and one that is a week old. The oldest of this week waits to become that one
    old, recent = [day for day in known if day <= today - WEEK], [day for day in known if today - WEEK < day < today]
    for day in known.keys() - {*old[:1], *recent[-1:]}:
        known[day].unlink(missing_ok=True)
