"""Export and import of the history. Importing the same file twice changes nothing."""

import contextlib
import csv
import io
import os
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import legacy, running
from .store import Store, TooRecent, greatest, utc_now

DATABASE = "history.sqlite3"
TABLES = {
    "traffic.csv": "SELECT r.name AS repository, day, views, visitors, clones, cloners FROM traffic",
    "totals.csv": "SELECT r.name AS repository, day, stars, watchers, forks, issues AS open_issues,"
    " pulls AS open_pull_requests, downloads FROM counts",
    "downloads.csv": "SELECT r.name AS repository, tag, t.name AS file, day, downloads FROM assets",
    "releases.csv": "SELECT r.name AS repository, day, tag, t.name AS name FROM releases",
    "sources.csv": "SELECT r.name AS repository, day, kind, t.name AS name, views, visitors FROM sources",
}


class Unusable(Exception):
    """Why a file cannot be imported, in plain words."""


@dataclass(frozen=True)
class Merge:
    """What an import adds."""

    days: int  # new, or known better
    repositories: int  # that receive them

    def __str__(self):
        if not self.days:
            return "Everything in this file is already in the history."
        days = "1 day" if self.days == 1 else f"{self.days:,} days"
        names = "1 repository" if self.repositories == 1 else f"{self.repositories} repositories"
        return f"This file adds or completes {days} of history for {names}."


# ---------------------------------------------------------------------------- export


def copy_database(store, path):
    """A complete copy in one file, even while a collection is writing."""
    with contextlib.closing(sqlite3.connect(path)) as copy:
        store.connection.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")


def export(store, path):
    """Writes the database and readable tables in one archive. An unknown number is an empty cell."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / DATABASE
            copy_database(store, copy)
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(copy, DATABASE)
                for name, query in TABLES.items():
                    archive.writestr(name, _csv(store, query))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _csv(store, query):
    cursor = store.connection.execute(f"{query} t JOIN repositories r ON r.id = t.repository ORDER BY 1, 2, 3, 4")
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow([column[0] for column in cursor.description])
    writer.writerows(cursor)
    return text.getvalue()


# ---------------------------------------------------------------------------- import


def preview(store, path):
    """What an import would add. Writes nothing."""
    with _readable(path) as file:
        return _merge(store, file, keep=False)


def merge(store, path):
    """Joins the history of a file to this one, after a copy of the present one. Returns (Merge, copy)."""
    with _readable(path) as file, running.collection(patience=0) as mine:
        if not mine:
            raise Unusable("A collection is running. Try again when it is finished.")
        backup = store.path.parent / "backups" / f"before-import-{utc_now():%Y%m%d-%H%M%S-%f}.sqlite3"
        backup.parent.mkdir(exist_ok=True)
        copy_database(store, backup)
        return _merge(store, file, keep=True), backup


@contextlib.contextmanager
def _readable(path):
    """The database of an export, of this version or of version 2.0, as a file of this version."""
    path = Path(path)
    with tempfile.TemporaryDirectory() as folder:
        source, ready = Path(folder) / "source.sqlite3", Path(folder) / "ready.sqlite3"
        try:
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive, archive.open(DATABASE) as packed, open(source, "wb") as file:
                    shutil.copyfileobj(packed, file)
            else:
                shutil.copyfile(path, source)
                with contextlib.suppress(FileNotFoundError):  # what is not yet in the main file
                    shutil.copyfile(f"{path}-wal", f"{source}-wal")
            if legacy.is_from_2_0(source):
                legacy.convert(source, ready)
            else:
                _check(source)
                Store(source).close()
                ready = source
        except KeyError:
            raise Unusable("This archive does not hold a history of GitHub Project Monitor.") from None
        except TooRecent:
            raise Unusable("This history was made by a later version of the program. Update it first.") from None
        except sqlite3.Error:
            raise Unusable("This file is not a history of GitHub Project Monitor.") from None
        except (OSError, zipfile.BadZipFile) as error:
            raise Unusable(f"This file could not be read: {error}") from None
        yield ready


def _check(path):
    with contextlib.closing(sqlite3.connect(path)) as file:
        if not file.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'counts'").fetchone():
            raise sqlite3.DatabaseError


class _Undo(Exception):
    pass


def _merge(store, file, keep):
    changed = set()
    store.connection.execute("ATTACH ? AS other", (str(file),))
    try:
        with contextlib.suppress(_Undo), store.writing():
            before = _days(store)
            for row in store.rows("SELECT * FROM other.repositories"):
                _merge_repository(store, row)
            store.connection.execute(
                "INSERT INTO marks SELECT * FROM other.marks WHERE true"
                f" ON CONFLICT(url) DO UPDATE SET {greatest('done')}, {greatest('notified')}"
            )
            changed = {row[:2] for row in _days(store) - before}
            if not keep:
                raise _Undo
    finally:
        store.connection.execute("DETACH other")
    return Merge(len(changed), len({repository for repository, _ in changed}))


def _days(store):
    rows = store.rows("SELECT repository, day, views, visitors, clones, cloners FROM traffic")
    rows += store.rows("SELECT * FROM counts")
    return set(map(tuple, rows))


def _merge_repository(store, row):
    facts = dict(row)
    del facts["id"]
    target = store.find(row["github_id"], row["name"])
    if target is None:
        target = store.connection.execute(
            f"INSERT INTO repositories({', '.join(facts)}) VALUES({', '.join('?' * len(facts))})", tuple(facts.values())
        ).lastrowid
    else:  # what is known here wins
        del facts["gone"]
        store.connection.execute(
            f"UPDATE repositories SET {', '.join(f'{name} = coalesce({name}, ?)' for name in facts)} WHERE id = ?",
            (*facts.values(), target),
        )
        store.connection.execute(
            "UPDATE repositories SET past_until = max(past_until, ?) WHERE id = ? AND past_until < ?",
            (row["past_until"], target, row["past_until"]),
        )
    store.join("other", row["id"], target)
    store.connection.execute(
        "INSERT OR IGNORE INTO names SELECT name, ? FROM other.names WHERE repository = ?", (target, row["id"])
    )
    store.drop_days_before_creation(target)
