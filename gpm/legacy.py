"""The database of version 2.0, or of 1.0, turned into one of this version.

What they wrote without knowing becomes unknown: the watchers, always 0, and what they stored when
GitHub refused to answer. The days before the creation of a repository, also stored as zeros, are
removed at the first collection, which tells the date of the creation (Store.save_repository).
"""

import contextlib
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from . import words
from .rescue import Rewriting, copy_database
from .store import stamp

KINDS = {"issue_opened": "issue", "pull_request_opened": "pull", "external_comment": "comment"}
ATTENTION = {"assigned_issue": "assigned", "review_requested": "review"}
COUNTED = "stars", "forks", "release_downloads", "open_issues", "open_pulls"


def is_from_2_0(path):
    with contextlib.closing(sqlite3.connect(path)) as old:
        return bool(old.execute("SELECT 1 FROM sqlite_master WHERE name = 'traffic_daily'").fetchone())


def take_over(old_path, new_path):
    """Makes the history of this version from that of version 2.0. Returns what to tell the user."""
    with tempfile.TemporaryDirectory(dir=new_path.parent) as folder:
        ready = Path(folder) / "ready.sqlite3"
        try:
            rows, left_out = convert(copy_database(old_path, folder), ready)
            reason = "" if rows or not left_out else "it is damaged"
        except (sqlite3.Error, OSError) as error:
            reason = words.reason(error)
        if reason:
            return [
                f"The history of version 2.0 could not be read: {reason}. A new one was started, and the old one"
                f" was left as it is: {old_path}"
            ]
        os.replace(ready, new_path)
    if left_out:
        return [
            f"The history of version 2.0 was taken over, except {words.plural(left_out, 'line')} that could not be"
            f" read. The old file was left as it is: {old_path}"
        ]
    return [f"The history of version 2.0 was taken over. The old file is no longer used, you may delete it: {old_path}"]


def convert(old_path, new_path):
    """Writes a new database at ``new_path``. Returns (lines, how many others could not be used)."""
    with Rewriting(old_path, new_path) as copy:
        copy.old.row_factory = sqlite3.Row
        numbers = _repositories(copy)
        _traffic(copy, numbers)
        _counts(copy, {name: number for name, (number, _) in numbers.items()})
        _activity(copy, {name: number for name, (number, _) in numbers.items()})
    return copy.rows, copy.left_out


def _utc(text):
    """A moment as it is written in this version; None if it cannot be read."""
    try:
        return stamp(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except (AttributeError, OverflowError, TypeError, ValueError):
        return None


def _insert(copy, table, **values):
    with copy.one_row():
        return copy.new.connection.execute(
            f"INSERT INTO {table}({', '.join(values)}) VALUES({', '.join('?' * len(values))}) ON CONFLICT DO NOTHING",
            tuple(values.values()),
        ).lastrowid


def _repositories(copy):
    """{name: (our number, last collection)}"""
    numbers = {}
    columns = "full_name", "description", "visibility", "archived", "default_branch", "last_collected"
    for row in copy.read("repositories", columns):
        name = row["full_name"]
        number = _insert(
            copy, "repositories", name=name, description=row["description"], private=row["visibility"] == "private",
            archived=row["archived"] or 0, branch=row["default_branch"], choice=1,
        )  # fmt: skip
        if number:
            numbers[name] = number, _utc(row["last_collected"])
    return numbers


def _traffic(copy, numbers):
    for row in copy.read("traffic_daily", ("full_name", "day", "views", "uniques", "clones", "clone_uniques")):
        if row["full_name"] in numbers:
            number, read_at = numbers[row["full_name"]]
            read_at = read_at or f"{row['day']}T00:00:00Z"  # it was read some day: this one at the earliest
            _insert(
                copy, "traffic", repository=number, day=row["day"], views=row["views"], visitors=row["uniques"],
                clones=row["clones"], cloners=row["clone_uniques"], views_read=read_at, clones_read=read_at,
            )  # fmt: skip


def _counts(copy, numbers):
    downloads = {}
    rows = [
        row for row in copy.read("snapshots", ("full_name", "collected_on", *COUNTED)) if row["full_name"] in numbers
    ]
    for row in sorted(rows, key=lambda row: str(row["collected_on"])):
        number = numbers[row["full_name"]]
        counts = {"stars": row["stars"], "forks": row["forks"]}
        # The downloads of all time do not come back to 0: that day, GitHub had refused to answer
        if row["release_downloads"] or not downloads.get(number):
            downloads[number] = row["release_downloads"]
            counts.update(issues=row["open_issues"], pulls=row["open_pulls"], downloads=row["release_downloads"])
        _insert(copy, "counts", repository=number, day=row["collected_on"], **counts)


def _activity(copy, numbers):
    for row in copy.read("events", ("full_name", "event_type", "title", "body", "actor", "url", "created_at")):
        if row["full_name"] in numbers:
            _insert(
                copy, "events", repository=numbers[row["full_name"]], url=row["url"], kind=KINDS.get(row["event_type"]),
                title=row["title"] or "(no title)", actor=row["actor"] or "a deleted account", text=row["body"],
                at=_utc(row["created_at"]),
            )  # fmt: skip
    for row in copy.read("action_items", ("full_name", "kind", "title", "url", "actor", "updated_at")):
        if row["full_name"] in numbers:
            _insert(
                copy, "attention", url=row["url"], kind=ATTENTION.get(row["kind"], "assigned"),
                repository=numbers[row["full_name"]], name=row["full_name"], title=row["title"] or "(no title)",
                actor=row["actor"], at=_utc(row["updated_at"]),
            )  # fmt: skip
    for row in copy.read("collection_runs", ("collected_at", "repositories", "errors")):
        moment, followed = _utc(row["collected_at"]), row["repositories"]
        failed = len(str(row["errors"] or "").splitlines())
        collected = max(0, followed - failed) if isinstance(followed, int) else None
        _insert(copy, "runs", started=moment, finished=moment, followed=followed, collected=collected)
