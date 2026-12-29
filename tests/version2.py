"""An invented database of the old version, which called itself 2.0, with the same tables and the same defects."""

import sqlite3

TABLES = """
CREATE TABLE repositories(
  full_name TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, html_url TEXT, default_branch TEXT,
  stars INTEGER, watchers INTEGER, forks INTEGER, open_issues INTEGER, open_pulls INTEGER, archived INTEGER,
  updated_at TEXT, pushed_at TEXT, visibility TEXT, traffic_available INTEGER, last_collected TEXT);
CREATE TABLE traffic_daily(
  full_name TEXT NOT NULL, day TEXT NOT NULL, views INTEGER, uniques INTEGER, clones INTEGER,
  clone_uniques INTEGER, PRIMARY KEY(full_name, day));
CREATE TABLE snapshots(
  full_name TEXT NOT NULL, collected_on TEXT NOT NULL, release_downloads INTEGER, open_issues INTEGER,
  open_pulls INTEGER, stars INTEGER, watchers INTEGER, forks INTEGER, PRIMARY KEY(full_name, collected_on));
CREATE TABLE collection_runs(
  collected_at TEXT PRIMARY KEY, repositories INTEGER, traffic_repositories INTEGER, errors TEXT);
CREATE TABLE action_items(
  full_name TEXT NOT NULL, item_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT, url TEXT, actor TEXT,
  updated_at TEXT, reason TEXT, PRIMARY KEY(full_name, item_id, kind));
CREATE TABLE contributors(
  full_name TEXT NOT NULL, login TEXT NOT NULL, contributions INTEGER, avatar_url TEXT, html_url TEXT,
  collected_on TEXT NOT NULL, PRIMARY KEY(full_name, login, collected_on));
CREATE TABLE events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, event_type TEXT NOT NULL, event_id TEXT NOT NULL,
  title TEXT, body TEXT, actor TEXT, url TEXT, created_at TEXT, is_read INTEGER NOT NULL DEFAULT 0,
  UNIQUE(full_name, event_type, event_id));
"""
READ = "2026-06-14T08:20:00+00:00"


def create(path):
    """octo/old was renamed octo/new; a refused request was stored as zeros on 13 June."""
    path.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(path)
    database.executescript(TABLES)
    insert = database.executemany
    insert(
        "INSERT INTO repositories VALUES(?,?,'A tool','',?,5,0,1,1,0,0,'','','public',1,?)",
        [("octo/old", "old", "main", READ), ("octo/new", "new", "main", READ)],
    )
    insert(
        "INSERT INTO traffic_daily VALUES(?,?,?,?,?,?)",
        [
            ("octo/old", "2026-05-01", 7, 3, 1, 1),
            ("octo/old", "2026-06-10", 10, 4, 2, 2),
            ("octo/new", "2026-06-10", 9, 5, 2, 2),
            ("octo/new", "2026-06-12", 0, 0, 0, 0),
            ("octo/new", "2024-12-31", 0, 0, 0, 0),
        ],
    )
    insert(
        "INSERT INTO snapshots VALUES(?,?,?,?,?,?,?,?)",
        [
            ("octo/new", "2026-06-11", 0, 1, 0, 5, 0, 1),
            ("octo/new", "2026-06-12", 540, 1, 0, 5, 0, 1),
            ("octo/new", "2026-06-13", 0, 0, 0, 5, 0, 1),
            ("octo/new", "2026-06-14", 541, 1, 0, 5, 0, 1),
        ],
    )
    insert("INSERT INTO collection_runs VALUES(?,2,2,?)", [("2026-06-13T08:20:00+00:00", "octo/new: 502"), (READ, "")])
    url, day = "https://github.com/octo/new/issues/3", "2026-06-13"
    insert(
        "INSERT INTO events(full_name, event_type, event_id, title, body, actor, url, created_at)"
        " VALUES('octo/new', ?, ?, 'It crashes', 'Help', ?, ?, ?)",
        [
            ("issue_opened", "1", "alice", url, f"{day}T10:00:00Z"),
            ("external_comment", "2", "bob", f"{url}#issuecomment-2", f"{day}T11:00:00Z"),
        ],
    )
    database.execute(
        "INSERT INTO action_items VALUES('octo/new', '3', 'assigned_issue', 'It crashes', ?, 'alice', ?, 'Issue')",
        (url, f"{day}T10:00:00Z"),
    )
    database.commit()
    database.close()
