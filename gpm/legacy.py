"""The database of the old program, which called itself 2.0, or 1.0, turned into one of this version.

What they wrote without knowing becomes unknown: the watchers, always 0, and what they stored when
GitHub refused to answer. The days before the creation of a repository, also stored as zeros, are
removed at the first collection, which tells the date of the creation (Store.save_repository).
"""

import contextlib
import sqlite3
from datetime import datetime
from pathlib import Path

from .rewriting import Rewriting, copy_file
from .store import is_damaged, stamp

KINDS = {"issue_opened": "issue", "pull_request_opened": "pull", "external_comment": "comment"}
ATTENTION = {"assigned_issue": "assigned", "review_requested": "review"}
COUNTED = "stars", "forks", "release_downloads", "open_issues", "open_pulls"


def take_over(old_path, new_path, folder):
    """Makes the history of this version from that of the old one, with the help of a folder. Returns what to say."""
    try:
        rows, lost = convert(_copy(old_path, folder), new_path)
    except sqlite3.DatabaseError as error:
        if not is_damaged(error):
            raise  # it is busy, the disk is full…: nothing is lost, and it can be tried again
        rows, lost = 0, "all"
    if lost and not rows:
        return (
            "The history of the old version could not be read: it is damaged. A new one was started, and the old one"
            f" was left as it is: {old_path}"
        )
    if lost:
        return (
            f"The history of the old version was taken over, except {lost} that could not be read. The old file was"
            f" left as it is: {old_path}"
        )
    return (
        f"The history of the old version was taken over. The old file is no longer used, you may delete it: {old_path}"
    )


def _copy(path, folder):
    """A copy to read of a database that the old program may be writing."""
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


def convert(old_path, new_path):
    """Writes a new database at ``new_path``. Returns (lines, what could not be used, in words)."""
    with Rewriting(old_path, new_path) as copy:
        copy.old.row_factory = sqlite3.Row
        numbers = _repositories(copy)
        _traffic(copy, numbers)
        _counts(copy, {name: number for name, (number, _) in numbers.items()})
        _activity(copy, {name: number for name, (number, _) in numbers.items()})
    return copy.rows, copy.lost


def _utc(text):
    """A moment as it is written in this version; None if it cannot be read."""
    try:
        return stamp(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except (AttributeError, OverflowError, TypeError, ValueError):
        return None


def _insert(copy, table, **values):
    return copy.write(
        f"INSERT INTO {table}({', '.join(values)}) VALUES({', '.join('?' * len(values))}) ON CONFLICT DO NOTHING",
        tuple(values.values()),
    )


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
