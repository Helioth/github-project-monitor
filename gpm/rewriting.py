"""The rows of a file made by someone else, or by the old version, written again in a new history.

SQLite checks each value (store.DOMAINS), so that a new history only holds what can be read later.
"""

import contextlib
import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

from . import words
from .store import Damaged, Store, expected, utc_now


class Rewriting:
    """Reads an old file, writes a new history. What cannot be used is left out, or with ``strict`` raises Damaged."""

    def __init__(self, source, path, strict=False):
        self.new, self.old, self.strict = Store(path), sqlite3.connect(source), strict
        if not strict:  # else SQLite refuses to read anything in a file that was cut
            self.old.execute("PRAGMA writable_schema = ON")
        self.old.text_factory = lambda text: text.decode(errors="replace").replace("\0", "")
        self.rows = self.left_out = 0
        self.cut = False  # a table could not be read to its end: nobody knows how many lines it had

    def __enter__(self):
        self.new.connection.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, kind, *_):
        with contextlib.closing(self.old), contextlib.closing(self.new):
            if kind is None:
                self._drop_the_future()
                self.new.connection.execute("COMMIT")
                self.new.connection.execute("PRAGMA journal_mode = DELETE")  # one file, that can be renamed

    @property
    def lost(self):
        """What had to be left out, in words."""
        return "a part" if self.cut else words.plural(self.left_out, "line") if self.left_out else ""

    def read(self, table, columns):
        """The rows of a table, with these columns only. What it does not have is NULL."""
        try:
            is_table = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"  # and not a program: a view
            present = {row[1] for row in self.old.execute(f"PRAGMA table_info({table})")}
            if not self.old.execute(is_table, (table,)).fetchone() or (self.strict and set(columns) - present):
                if self.strict:
                    raise Damaged(f"“{table}” is not complete")
                return
            asked = (name if name in present else f"NULL AS {name}" for name in columns)
            yield from self.old.execute(f"SELECT {', '.join(asked)} FROM {table}")
        except sqlite3.Error:
            if self.strict:
                raise
            self.cut = True

    def write(self, question, values):
        """Writes a row and returns its number. A value that cannot be used only loses this row."""
        try:
            number = self.new.connection.execute(question, values).lastrowid
        except sqlite3.Error as error:
            if not is_impossible(error):  # the disk is full…
                raise
            self.left_out += 1
            return None
        self.rows += 1
        return number

    def _drop_the_future(self):
        """One day in the year 9999 would make millions of days to draw."""
        tomorrow = (utc_now() + timedelta(days=1)).date().isoformat()
        for table, columns in expected().items():
            for column in {"day", "until", "created", "gone"} & set(columns):
                late = self.new.connection.execute(f"DELETE FROM {table} WHERE {column} > ?", (tomorrow,)).rowcount
                if late and self.strict:
                    raise Damaged("it holds days of the future")
                self.left_out += late


def is_impossible(error):
    """Whether a value was refused by the rules of the history. A day called “now” is not an IntegrityError."""
    return isinstance(error, sqlite3.IntegrityError) or "non-deterministic" in str(error)


def copy_file(path, folder):
    """A copy of a database to read, with what is not yet in its main file."""
    source = Path(folder) / "source.sqlite3"
    shutil.copyfile(path, source)
    with contextlib.suppress(FileNotFoundError):
        shutil.copyfile(f"{path}-wal", f"{source}-wal")
    return source
