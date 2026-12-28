"""The database of version 2.0, turned into one of this version.

What version 2.0 wrote without knowing becomes unknown: the watchers, always 0, and what it stored
when GitHub refused to answer. The days before the creation of a repository, also stored as zeros,
are removed at the first collection, which tells the date of the creation (Store.save_repository).
"""

import contextlib
import os
import sqlite3
from datetime import datetime

from .store import Store, stamp

KINDS = {"issue_opened": "issue", "pull_request_opened": "pull", "external_comment": "comment"}
ATTENTION = {"assigned_issue": "assigned", "review_requested": "review"}


def is_from_2_0(path):
    with contextlib.closing(_open(path)) as old:
        return bool(old.execute("SELECT 1 FROM sqlite_master WHERE name = 'traffic_daily'").fetchone())


def take_over(old_path, new_path):
    """Makes the history of this version from that of version 2.0. Returns what to tell the user."""
    temporary = new_path.with_name(f"{new_path.name}.converting")
    temporary.unlink(missing_ok=True)
    try:
        convert(old_path, temporary)
    except (sqlite3.Error, OSError) as error:
        temporary.unlink(missing_ok=True)
        return [
            f"The history of version 2.0 could not be read ({error}). It was left as it is: {old_path}. "
            "You can try again with Preferences › Data › Import."
        ]
    os.replace(temporary, new_path)
    return [f"The history of version 2.0 was taken over. The old file is no longer used, you may delete it: {old_path}"]


def convert(old_path, new_path):
    """Writes a new database at ``new_path``. The old one is only read."""
    copy = sqlite3.connect(":memory:")
    with contextlib.closing(_open(old_path)) as old:
        old.backup(copy)
    copy.row_factory = sqlite3.Row
    with contextlib.closing(copy), contextlib.closing(Store(new_path)) as new:
        with new.writing():
            _fill(copy, new)
        new.connection.execute("PRAGMA journal_mode = DELETE")  # one file, that can be renamed


def _open(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=20)


def _utc(text):
    return stamp(datetime.fromisoformat(text.replace("Z", "+00:00"))) if text else None


def _fill(old, new):
    insert = new.connection.execute
    numbers = {}
    for row in old.execute("SELECT * FROM repositories"):
        name, private = row["full_name"], row["visibility"] == "private"
        numbers[name] = insert(
            "INSERT INTO repositories(name, description, private, archived, branch, choice) VALUES(?,?,?,?,?,1)",
            (name, row["description"], private, row["archived"] or 0, row["default_branch"]),
        ).lastrowid  # fmt: skip
        _traffic(old, new, name, numbers[name], _utc(row["last_collected"]))
        _counts(old, new, name, numbers[name])
    for row in old.execute("SELECT * FROM events"):
        if row["full_name"] in numbers and row["url"]:
            insert(
                "INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)",
                (numbers[row["full_name"]], row["url"], KINDS.get(row["event_type"], row["event_type"]),
                 row["title"], row["actor"], _utc(row["created_at"]), row["body"]),
            )  # fmt: skip
    for row in old.execute("SELECT * FROM action_items"):
        if row["full_name"] in numbers and row["url"]:
            insert(
                "INSERT OR IGNORE INTO attention VALUES(?,?,?,?,?,?,?)",
                (row["url"], ATTENTION.get(row["kind"], "assigned"), numbers[row["full_name"]], row["full_name"],
                 row["title"], row["actor"], _utc(row["updated_at"])),
            )  # fmt: skip
    for row in old.execute("SELECT * FROM collection_runs ORDER BY collected_at"):
        moment, failed = _utc(row["collected_at"]), (row["errors"] or "").splitlines()
        insert(
            "INSERT INTO runs(started, finished, followed, collected) VALUES(?,?,?,?)",
            (moment, moment, row["repositories"], max(0, (row["repositories"] or 0) - len(failed))),
        )


def _traffic(old, new, name, number, read_at):
    for row in old.execute("SELECT * FROM traffic_daily WHERE full_name = ?", (name,)):
        new.connection.execute(
            "INSERT INTO traffic VALUES(?,?,?,?,?,?,?,?)",
            (number, row["day"], row["views"], row["uniques"], row["clones"], row["clone_uniques"], read_at, read_at),
        )


def _counts(old, new, name, number):
    downloads = 0
    for row in old.execute("SELECT * FROM snapshots WHERE full_name = ? ORDER BY collected_on", (name,)):
        counts = {"stars": row["stars"], "forks": row["forks"]}
        # The downloads of all time do not come back to 0: that day, GitHub had refused to answer
        if row["release_downloads"] or not downloads:
            downloads = row["release_downloads"] or 0
            counts.update(issues=row["open_issues"], pulls=row["open_pulls"], downloads=downloads)
        new.save_counts(number, row["collected_on"], counts)
