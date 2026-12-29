"""Export and import of the history. Importing the same file twice changes nothing."""

import contextlib
import csv
import io
import os
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from . import legacy, opening, running
from .rewriting import Rewriting, copy_file, is_impossible
from .store import HISTORY, VERSION, Damaged, Store, TooRecent, expected, greatest, is_damaged, utc_now
from .words import plural, reason

DATABASE = "history.sqlite3"
TABLES = {
    "traffic.csv": "SELECT r.name AS repository, day, views, visitors, clones, cloners FROM traffic",
    "totals.csv": "SELECT r.name AS repository, day, stars, watchers, forks, issues AS open_issues,"
    " pulls AS open_pull_requests, downloads FROM counts",
    "downloads.csv": "SELECT r.name AS repository, tag, t.name AS file, day, downloads FROM assets",
    "releases.csv": "SELECT r.name AS repository, day, tag, t.name AS name FROM releases",
    "sources.csv": "SELECT r.name AS repository, day, kind, t.name AS name, views, visitors FROM sources",
}
DAILY = {"traffic": 1, "counts": 1, "past": 2}  # {table: position of the day}, the repository being the first
LARGEST = 500_000_000  # bytes: ten years of forty repositories are twenty times smaller


class Unusable(Exception):
    """Why a file cannot be imported, in plain words."""


@dataclass(frozen=True)
class Merge:
    """What an import adds."""

    days: int  # new, or known better
    details: int  # everything else: releases, messages, where the visitors come from…
    received: frozenset  # the numbers of the repositories that get them
    left_out: str = ""  # what cannot be used of an old history

    def __bool__(self):
        return bool(self.days or self.details)

    def __str__(self):
        owners = plural(len(self.received), "repository", "repositories")
        if self.days:
            text = f"This file adds or completes {plural(self.days, 'day')} of history for {owners}."
        elif self.details:
            text = "This file adds details to the history: releases, messages, origins of the visitors…"
        else:
            text = "Everything in this file is already in the history."
        return text + (f" It cannot be read completely: {self.left_out} will be left out." if self.left_out else "")


# ---------------------------------------------------------------------------- export


def export(store, path):
    """Writes the database and readable tables in one archive. An unknown number is an empty cell."""
    path = Path(path)
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / DATABASE
            store.copy_to(copy)
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(copy, DATABASE)
                with contextlib.closing(Store(copy)) as same:  # a collection may be writing in the other one
                    for name, query in TABLES.items():
                        archive.writestr(name, _csv(same, query))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _csv(store, query):
    nobody = " WHERE t.name != ''" if "FROM sources" in query else ""  # the day when nobody came
    cursor = store.connection.execute(
        f"{query} t JOIN repositories r ON r.id = t.repository{nobody} ORDER BY 1, 2, 3, 4"
    )
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow([column[0] for column in cursor.description])
    writer.writerows(cursor)
    return text.getvalue()


# ---------------------------------------------------------------------------- import


def preview(store, path):
    """What an import would add. Writes nothing."""
    with _readable(path) as (file, left_out):
        return _merge(store, file, left_out, keep=False)


def merge(store, path):
    """Joins the history of a file to this one, after a copy of the present one. Returns (Merge, copy)."""
    with _readable(path) as (file, left_out), running.collection(patience=0) as mine:
        if not mine:
            raise Unusable(running.BUSY)
        backup = store.path.parent / opening.FOLDER / f"before-import-{utc_now():%Y%m%d-%H%M%S-%f}.sqlite3"
        backup.parent.mkdir(exist_ok=True)
        store.copy_to(backup)
        return _merge(store, file, left_out, keep=True), backup


@contextlib.contextmanager
def _readable(path):
    """The history of an export, as a file of this version where every value was checked.

    Yields (file, what cannot be used in an old version).
    """
    with tempfile.TemporaryDirectory() as folder:
        ready = Path(folder) / "ready.sqlite3"
        try:
            source, left_out = _unpacked(Path(path), folder), ""
            tables = _tables(source)
            if "traffic_daily" in tables:  # of the old version
                rows, left_out = legacy.convert(source, ready)
                if left_out and not rows:
                    raise Damaged("nothing in it can be read")
            elif "counts" in tables:
                _rewrite(source, ready)
            else:
                raise Unusable("This file is not a history of GitHub Project Monitor.")
        except TooRecent:
            raise Unusable("This history was made by a later version of the program: see Menu › About.") from None
        except (sqlite3.Error, OSError, EOFError, zipfile.BadZipFile, zlib.error) as error:
            if is_damaged(error):
                why = error if isinstance(error, Damaged) else "it cannot be read"
                raise Unusable(f"This history is damaged, nothing was imported: {why}.") from None
            raise Unusable(f"This file could not be read: {reason(error)}.") from None
        yield ready, left_out


def _unpacked(path, folder):
    """The database, alone or in an archive, in a folder of ours."""
    if not zipfile.is_zipfile(path):
        _check_size(path.stat().st_size)
        return copy_file(path, folder)
    source = Path(folder) / "source.sqlite3"
    with zipfile.ZipFile(path) as archive:
        if DATABASE not in archive.namelist():
            raise Unusable("This archive does not hold a history of GitHub Project Monitor.")
        _check_size(archive.getinfo(DATABASE).file_size)
        with archive.open(DATABASE) as packed, open(source, "wb") as file:
            shutil.copyfileobj(packed, file)
    return source


def _check_size(size):
    if size > LARGEST:
        raise Unusable(f"This file is too large to be a history ({size // 1_000_000:,} MB).")


def _tables(path):
    """The names of its tables; nothing if it is not a database."""
    with contextlib.closing(sqlite3.connect(path)) as file:
        try:
            file.execute("PRAGMA writable_schema = ON")  # else SQLite refuses to read anything in a file that was cut
            return {name for (name,) in file.execute("SELECT name FROM sqlite_master")}
        except sqlite3.DatabaseError:
            return set()


def _rewrite(source, path):
    """Every row of a file of this version, in a new history. One value that is not possible refuses the file."""
    with Rewriting(source, path, strict=True) as copy:
        if copy.old.execute("PRAGMA user_version").fetchone()[0] > VERSION:
            raise TooRecent
        for table, columns in expected().items():
            question = f"INSERT INTO {table} VALUES({', '.join('?' * len(columns))})"
            try:
                copy.new.connection.executemany(question, copy.read(table, columns))
            except sqlite3.Error as error:
                if is_impossible(error):
                    raise Damaged(f"“{table}” holds a value that is not possible") from error
                raise


class _Undo(Exception):
    pass


def _merge(store, file, left_out, keep):
    store.connection.execute("ATTACH ? AS other", (str(file),))
    try:
        with contextlib.suppress(_Undo), store.writing():
            before = _content(store)
            for row in store.rows("SELECT * FROM other.repositories"):
                _merge_repository(store, row)
            store.connection.execute(
                "INSERT INTO marks SELECT * FROM other.marks WHERE true"
                f" ON CONFLICT(url) DO UPDATE SET {greatest('done')}, {greatest('notified')}"
            )
            after = _content(store)
            if not keep:
                raise _Undo
    finally:
        store.connection.execute("DETACH other")
    new = {table: after[table] - before[table] for table in after}
    days = {(row[0], row[position]) for table, position in DAILY.items() for row in new.pop(table)}
    return Merge(len(days), sum(map(len, new.values())), frozenset(repository for repository, _ in days), left_out)


def _content(store):
    """{table: its rows}, to see what an import changes."""
    names = *HISTORY, "repositories", "names", "marks"
    return {name: set(map(tuple, store.connection.execute(f"SELECT * FROM {name}"))) for name in names}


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
    store.join("other", row["id"], target)
    store.connection.execute(
        "INSERT OR IGNORE INTO names SELECT name, ? FROM other.names WHERE repository = ?", (target, row["id"])
    )
    store.drop_days_before_creation(target)
