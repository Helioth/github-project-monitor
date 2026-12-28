"""The rows of a file that may be damaged, or made by someone else, written again in a new history.

SQLite checks each value (store.DOMAINS), so that a new history only holds what can be read later.
"""

import contextlib
import os
import shutil
import sqlite3
import tempfile
from datetime import timedelta
from pathlib import Path

from .store import VERSION, Store, TooRecent, expected, is_damaged, utc_now

ESSENTIAL = "id", "github_id", "node_id", "name"  # the first columns of a repository


class Rewriting:
    """Reads an old file, writes a new history, and counts what had to be left out.

    With ``strict``, what cannot be read raises sqlite3.Error instead.
    """

    def __init__(self, source, path, strict=False):
        self.new, self.old, self.strict = Store(path), sqlite3.connect(source), strict
        if not strict:  # else SQLite refuses to read anything in a file that was cut
            self.old.execute("PRAGMA writable_schema = ON")
        self.old.text_factory = lambda text: text.decode(errors="replace").replace("\0", "")
        self.rows = self.left_out = 0

    def __enter__(self):
        self.new.connection.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, kind, *_):
        with contextlib.closing(self.old), contextlib.closing(self.new):
            if kind is None:
                self._drop_the_future()
                self.new.connection.execute("COMMIT")
                self.new.connection.execute("PRAGMA journal_mode = DELETE")  # one file, that can be renamed

    def read(self, table, columns):
        """The rows of a table, with these columns only. What it does not have is NULL."""
        try:
            is_table = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"  # and not a program: a view
            present = {row[1] for row in self.old.execute(f"PRAGMA table_info({table})")}
            if not self.old.execute(is_table, (table,)).fetchone() or (self.strict and set(columns) - present):
                if self.strict:
                    raise sqlite3.DatabaseError(f"“{table}” is not complete")
                return
            asked = (name if name in present else f"NULL AS {name}" for name in columns)
            yield from self.old.execute(f"SELECT {', '.join(asked)} FROM {table}")
        except sqlite3.Error:
            if self.strict:
                raise
            self.left_out += 1

    @contextlib.contextmanager
    def one_row(self):
        """Around the writing of a row: a value that cannot be used only loses this row."""
        try:
            yield
            self.rows += 1
        except sqlite3.Error as error:
            if not is_impossible(error):  # the disk is full…
                raise
            self.left_out += 1

    def _drop_the_future(self):
        """One day in the year 9999 would make millions of days to draw."""
        tomorrow = (utc_now() + timedelta(days=1)).date().isoformat()
        for table, columns in expected().items():
            for column in {"day", "until", "created", "gone"} & set(columns):
                late = self.new.connection.execute(f"DELETE FROM {table} WHERE {column} > ?", (tomorrow,)).rowcount
                if late and self.strict:
                    raise sqlite3.IntegrityError("it holds days of the future")
                self.left_out += late


def is_impossible(error):
    """Whether a value was refused by the rules of the history. A day called “now” is not an IntegrityError."""
    return isinstance(error, sqlite3.IntegrityError) or "non-deterministic" in str(error)


def rewrite(source, path, strict=False):
    """Writes every row of a file of this version in a new history. Returns (rows, how many were left out)."""
    with Rewriting(source, path, strict) as copy:
        if strict and copy.old.execute("PRAGMA user_version").fetchone()[0] > VERSION:
            raise TooRecent
        for table, columns in expected().items():
            question = f"INSERT INTO {table} VALUES({', '.join('?' * len(columns))})"
            if strict:
                try:
                    copy.new.connection.executemany(question, copy.read(table, columns))
                except sqlite3.Error as error:
                    if is_impossible(error):
                        raise sqlite3.DatabaseError(f"“{table}” holds a value that is not possible") from error
                    raise
                continue
            for row in copy.read(table, columns):
                with copy.one_row():
                    copy.new.connection.execute(question, row)
                    continue
                if table == "repositories":  # its figures are worth more than what is said about it
                    essential = (
                        f"INSERT INTO repositories({', '.join(ESSENTIAL)}) VALUES({', '.join('?' * len(ESSENTIAL))})"
                    )
                    with copy.one_row():
                        copy.new.connection.execute(essential, row[: len(ESSENTIAL)])
    return copy.rows, copy.left_out


def copy_file(path, folder):
    """A copy of a database to read, with what is not yet in its main file."""
    source = Path(folder) / "source.sqlite3"
    shutil.copyfile(path, source)
    with contextlib.suppress(FileNotFoundError):
        shutil.copyfile(f"{path}-wal", f"{source}-wal")
    return source


def copy_database(path, folder):
    """The same for a file that another program may be writing."""
    source = Path(folder) / "source.sqlite3"
    address = f"{Path(path).resolve().as_uri()}?mode=ro"
    try:
        old, copy = sqlite3.connect(address, uri=True, timeout=20), sqlite3.connect(source)
        with contextlib.closing(old), contextlib.closing(copy):
            old.backup(copy)
        return source
    except sqlite3.DatabaseError as error:
        if not is_damaged(error):
            raise
        source.unlink(missing_ok=True)
        return copy_file(path, folder)


def rescue(path):
    """Replaces a damaged history by what can still be read of it. Returns what to tell the user."""
    kept = path.with_name(f"{path.stem}-damaged-{utc_now():%Y%m%d-%H%M%S}{path.suffix}")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        ready = Path(folder) / "ready.sqlite3"
        rows, left_out = rewrite(copy_file(path, folder), ready)
        for suffix in ("-wal", "-shm", ""):
            with contextlib.suppress(FileNotFoundError):
                os.replace(f"{path}{suffix}", f"{kept}{suffix}")
        os.replace(ready, path)
    if not rows:
        return f"The history could not be read any more. A new one was started; the old file is kept: {kept}"
    return (
        f"The history was damaged. What could be read was kept ({rows:,} lines), the rest was left out."
        f" The file as it was is here: {kept}"
    )
