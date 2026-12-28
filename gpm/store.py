"""The history, in an SQLite file. NULL and missing rows are unknown, which is never zero.

Two rules keep the history right whatever happens:
- a known value is never replaced by an unknown one, nor a day of traffic by a smaller one;
- everything read about a repository is written in one transaction.
"""

import contextlib
import os
import sqlite3
from datetime import datetime, timezone

from . import config

VERSION = 1
SCHEMA = """
CREATE TABLE repositories(
  id INTEGER PRIMARY KEY,
  github_id INTEGER UNIQUE,      -- of GitHub: it survives a change of name or of owner
  node_id TEXT,                  -- the same, for GraphQL
  name TEXT NOT NULL,            -- owner/name
  description TEXT,
  created TEXT,                  -- day
  private INTEGER NOT NULL DEFAULT 0,
  fork INTEGER NOT NULL DEFAULT 0,
  archived INTEGER NOT NULL DEFAULT 0,
  permission TEXT,               -- yours: ADMIN, MAINTAIN, WRITE, TRIAGE or READ
  branch TEXT,                   -- default branch, and its last commit
  head TEXT,
  choice INTEGER,                -- your choice: 1 is followed, 0 is not, NULL leaves it to the preferences
  gone TEXT,                     -- day since when GitHub does not know it any more
  no_traffic TEXT,               -- why its traffic cannot be read; empty if it can
  past_until TEXT                -- day up to which the table “past” is complete
);
CREATE TABLE names(              -- the former names
  name TEXT PRIMARY KEY COLLATE NOCASE,
  repository INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE traffic(
  repository INTEGER, day TEXT,
  views INTEGER, visitors INTEGER, clones INTEGER, cloners INTEGER,
  views_read TEXT, clones_read TEXT,  -- when: a day is final once read a full day after its end
  PRIMARY KEY(repository, day)
) WITHOUT ROWID;
CREATE TABLE windows(            -- the different visitors and cloners of the last 14 days
  repository INTEGER, day TEXT, visitors INTEGER, cloners INTEGER,
  PRIMARY KEY(repository, day)
) WITHOUT ROWID;
CREATE TABLE counts(             -- totals read on this day; downloads include the deleted files
  repository INTEGER, day TEXT,
  stars INTEGER, watchers INTEGER, forks INTEGER, issues INTEGER, pulls INTEGER, downloads INTEGER,
  PRIMARY KEY(repository, day)
) WITHOUT ROWID;
CREATE TABLE past(               -- dated events since the creation, recovered from GitHub
  repository INTEGER, kind TEXT, day TEXT, number INTEGER,
  PRIMARY KEY(repository, kind, day)
) WITHOUT ROWID;
CREATE TABLE releases(
  repository INTEGER, tag TEXT, name TEXT, day TEXT,
  PRIMARY KEY(repository, tag)
) WITHOUT ROWID;
CREATE TABLE assets(             -- total downloads of each file, only when they change
  repository INTEGER, asset INTEGER, day TEXT, tag TEXT, name TEXT, downloads INTEGER,
  PRIMARY KEY(repository, asset, day)
) WITHOUT ROWID;
CREATE TABLE sources(            -- “referrer” or “page”: totals of the last 14 days, only when they change
  repository INTEGER, kind TEXT, day TEXT, name TEXT, views INTEGER, visitors INTEGER,
  PRIMARY KEY(repository, kind, day, name)
) WITHOUT ROWID;
CREATE TABLE events(             -- what others did: issue, pull, comment or review
  repository INTEGER, url TEXT, kind TEXT, title TEXT, actor TEXT, at TEXT, text TEXT,
  PRIMARY KEY(repository, url)
) WITHOUT ROWID;
CREATE TABLE attention(          -- review, assigned, failed or waiting
  url TEXT, kind TEXT, repository INTEGER, name TEXT, title TEXT, actor TEXT, at TEXT,
  PRIMARY KEY(url, kind)
) WITHOUT ROWID;
CREATE TABLE marks(url TEXT PRIMARY KEY, done TEXT, notified TEXT) WITHOUT ROWID;
CREATE TABLE cursors(            -- up to when each source of events was read
  repository INTEGER, source TEXT, at TEXT,
  PRIMARY KEY(repository, source)
) WITHOUT ROWID;
CREATE TABLE runs(
  id INTEGER PRIMARY KEY, started TEXT, finished TEXT,
  login TEXT, followed INTEGER, collected INTEGER, problem TEXT
);
CREATE TABLE failures(run INTEGER, name TEXT, what TEXT, reason TEXT);
CREATE TABLE notes(text TEXT);   -- what the window must say once
"""

# What belongs to a repository, and how two histories are joined: the columns that identify a row,
# then those where the greatest value is kept.
HISTORY = {
    "traffic": ("day", "views visitors clones cloners views_read clones_read"),
    "windows": ("day", "visitors cloners"),
    "counts": ("day", "stars watchers forks issues pulls downloads"),
    "past": ("kind day", "number"),
    "releases": ("tag", "name day"),
    "assets": ("asset day", "tag name downloads"),
    "sources": ("kind day name", "views visitors"),
    "events": ("url", "kind title actor at text"),
}
KEPT_RUNS = 400


class TooRecent(Exception):
    """The file was made by a later version of the program."""


def utc_now():
    return datetime.now(timezone.utc)


def stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def greatest(column):
    """The greatest of the known value and of the one that arrives; NULL never wins."""
    return f"{column} = max(coalesce({column}, excluded.{column}), coalesce(excluded.{column}, {column}))"


def latest(column):
    """The value that arrives, unless it is unknown."""
    return f"{column} = coalesce(excluded.{column}, {column})"


class Store:
    """The open file. Rows are read by the name of their columns."""

    def __init__(self, path):
        self.path = path
        self.connection = sqlite3.connect(path, timeout=20, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        try:
            self._prepare()
        except BaseException:
            self.close()
            raise

    def _prepare(self):
        if self.rows("PRAGMA quick_check(1)")[0][0] != "ok":
            raise sqlite3.DatabaseError("malformed")
        version = self.value("PRAGMA user_version")
        if version > VERSION:
            raise TooRecent(f"{self.path} was made by a later version of GitHub Project Monitor. Update it first.")
        self.connection.execute("PRAGMA journal_mode = WAL")  # who reads does not wait for who writes
        self.connection.execute("PRAGMA synchronous = NORMAL")
        if version == 0:
            self.connection.executescript(f"BEGIN IMMEDIATE; {SCHEMA} PRAGMA user_version = {VERSION}; COMMIT;")

    def close(self):
        self.connection.close()

    @contextlib.contextmanager
    def writing(self):
        """Everything or nothing."""
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        self.connection.execute("COMMIT")

    def rows(self, query, *values):
        return self.connection.execute(query, values).fetchall()

    def value(self, query, *values):
        row = self.connection.execute(query, values).fetchone()
        return row[0] if row else None

    def _put(self, table, keys, values, rule):
        """Writes a row; ``rule`` decides between the values already known and the new ones."""
        row = {**keys, **values}
        self.connection.execute(
            f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))}) "
            f"ON CONFLICT({', '.join(keys)}) DO UPDATE SET {', '.join(rule(column) for column in values)}",
            tuple(row.values()),
        )

    # ------------------------------------------------------------------------ repositories

    def repositories(self):
        return self.rows("SELECT * FROM repositories ORDER BY name COLLATE NOCASE")

    def repository(self, identifier):
        return self.rows("SELECT * FROM repositories WHERE id = ?", identifier)[0]

    def find(self, github_id=None, name=None):
        """Our number of a repository: by its number on GitHub, or else by its name, past or present."""
        return (
            self.value("SELECT id FROM repositories WHERE github_id = ?", github_id)
            or self.value(
                "SELECT id FROM repositories WHERE name = ? COLLATE NOCASE AND (? IS NULL OR github_id IS NULL)"
                " ORDER BY gone IS NOT NULL",
                name, github_id,
            )
            or (None if github_id else self.value("SELECT repository FROM names WHERE name = ?", name))
        )  # fmt: skip

    def save_repository(self, facts, asked_as=None):
        """Writes what GitHub says of a repository and returns our number.

        ``asked_as`` is the row that was known by its name only: it may be a former name of a
        repository that is already here, and then both histories are joined.
        """
        identifier = self.find(facts["github_id"], facts["name"]) or asked_as
        if identifier is None:
            identifier = self.connection.execute("INSERT INTO repositories(name) VALUES(?)", (facts["name"],)).lastrowid
        if asked_as not in (None, identifier):
            self._absorb(asked_as, identifier)
        former = self.repository(identifier)["name"]
        if former.lower() != facts["name"].lower():
            self._remember_name(former, identifier)
            self._rename_links(former, facts["name"])
        known = {column: value for column, value in facts.items() if value is not None}
        self.connection.execute(
            f"UPDATE repositories SET gone = NULL, {', '.join(f'{column} = ?' for column in known)} WHERE id = ?",
            (*known.values(), identifier),
        )
        self.drop_days_before_creation(identifier)
        return identifier

    def drop_days_before_creation(self, identifier):
        """GitHub also answers 0 for these days, and version 2.0 stored it."""
        self.connection.execute(
            "DELETE FROM traffic WHERE repository = ? AND NOT coalesce(views, 0) + coalesce(clones, 0)"
            " AND day < (SELECT created FROM repositories WHERE id = repository)",
            (identifier,),
        )

    def _remember_name(self, name, identifier):
        self.connection.execute("INSERT OR REPLACE INTO names VALUES(?, ?)", (name, identifier))

    def _rename_links(self, former, name):
        for table in ("events", "attention", "marks"):
            self.connection.execute(
                f"UPDATE OR REPLACE {table} SET url = replace(url, :old, :new) WHERE instr(url, :old)",
                {"old": f"https://github.com/{former}/", "new": f"https://github.com/{name}/"},
            )
        self.connection.execute("UPDATE attention SET name = ? WHERE name = ?", (name, former))

    def _absorb(self, source, target):
        """Joins two rows that turn out to be the same repository."""
        self.join("main", source, target)
        old = self.repository(source)
        self.connection.execute(
            "UPDATE repositories SET choice = max(coalesce(choice, ?), coalesce(?, choice)) WHERE id = ?",
            (old["choice"], old["choice"], target),
        )
        self._remember_name(old["name"], target)
        self.forget(source)

    def join(self, schema, source, target):
        """Adds the history of a repository, maybe of another file, to that of a repository of this one."""
        for table, (keys, values) in HISTORY.items():
            keys, values = keys.split(), values.split()
            columns = ", ".join(keys + values)
            self.connection.execute(
                f"INSERT INTO main.{table}(repository, {columns}) "
                f"SELECT ?, {columns} FROM {schema}.{table} WHERE repository = ? "
                f"ON CONFLICT(repository, {', '.join(keys)}) DO UPDATE SET {', '.join(map(greatest, values))}",
                (target, source),
            )

    def forget(self, identifier):
        """Erases a repository and its history."""
        for table in (*HISTORY, "cursors", "attention", "names"):
            self.connection.execute(f"DELETE FROM {table} WHERE repository = ?", (identifier,))
        self.connection.execute("DELETE FROM repositories WHERE id = ?", (identifier,))

    def choose(self, identifier, followed):
        with self.writing():
            self.connection.execute("UPDATE repositories SET choice = ? WHERE id = ?", (int(followed), identifier))

    def mark_gone(self, identifier, day):
        self.connection.execute("UPDATE repositories SET gone = coalesce(gone, ?) WHERE id = ?", (day, identifier))

    # ------------------------------------------------------------------------ figures

    def save_traffic(self, repository, kind, answer, read_at):
        """Views or clones of each day, and the different people of the last 14 days."""
        people = {"views": "visitors", "clones": "cloners"}[kind]
        created = self.repository(repository)["created"] or ""
        for line in answer[kind]:
            day = line["timestamp"][:10]
            if day >= created:
                self._put(
                    "traffic",
                    {"repository": repository, "day": day},
                    {kind: line["count"], people: line["uniques"], f"{kind}_read": read_at},
                    greatest,
                )
        self._put("windows", {"repository": repository, "day": read_at[:10]}, {people: answer["uniques"]}, latest)

    def save_counts(self, repository, day, counts):
        self._put("counts", {"repository": repository, "day": day}, counts, latest)

    def save_releases(self, repository, day, releases):
        """Dates of the releases, and downloads of their files. Returns the downloads of all time."""
        known = {row["asset"]: row["downloads"] for row in self.last_assets(repository)}
        before = self.value("SELECT max(downloads) FROM counts WHERE repository = ?", repository) or 0
        for release in releases:
            if release.get("draft") or not release.get("published_at"):
                continue
            tag = release["tag_name"]
            facts = {"name": release.get("name") or tag, "day": release["published_at"][:10]}
            self._put("releases", {"repository": repository, "tag": tag}, facts, latest)
            for asset in release.get("assets") or []:
                if known.get(asset["id"], -1) < asset["download_count"]:
                    known[asset["id"]] = asset["download_count"]
                    self._put(
                        "assets",
                        {"repository": repository, "asset": asset["id"], "day": day},
                        {"tag": tag, "name": asset["name"], "downloads": asset["download_count"]},
                        greatest,
                    )
        removed = before - sum(known.values())
        if removed > 0:  # version 2.0 did not keep the count of each file
            self._put(
                "assets",
                {"repository": repository, "asset": 0, "day": day},
                {"tag": "", "name": "Files removed earlier", "downloads": known.get(0, 0) + removed},
                greatest,
            )
        return max(before, sum(known.values()))

    def last_assets(self, repository):
        """The last known downloads of each file, deleted ones included."""
        return self.rows(
            "SELECT asset, tag, name, downloads, max(day) AS day FROM assets WHERE repository = ? GROUP BY asset",
            repository,
        )

    def save_sources(self, repository, kind, day, rows):
        """Where visitors come from, or what they read: a new snapshot only if it changed."""
        before = {(row["name"], row["views"], row["visitors"]) for row in self.sources(repository, kind)}
        if before == set(rows):
            return
        self.connection.execute(
            "DELETE FROM sources WHERE repository = ? AND kind = ? AND day = ?", (repository, kind, day)
        )
        for name, views, visitors in rows:
            self._put(
                "sources",
                {"repository": repository, "kind": kind, "day": day, "name": name},
                {"views": views, "visitors": visitors},
                greatest,
            )

    def sources(self, repository, kind):
        """The last snapshot, with the day when each name was first seen."""
        return self.rows(
            "SELECT name, views, visitors, day, (SELECT min(day) FROM sources f WHERE f.repository = s.repository"
            "   AND f.kind = s.kind AND f.name = s.name) AS since FROM sources s"
            " WHERE repository = ? AND kind = ?"
            "   AND day = (SELECT max(day) FROM sources l WHERE l.repository = s.repository AND l.kind = s.kind)"
            " ORDER BY views DESC, name",
            repository, kind,
        )  # fmt: skip

    def save_past(self, repository, numbers, until):
        """Dated events: {kind: {day: number}}. A star taken back later was still given."""
        for kind, by_day in numbers.items():
            for day, number in by_day.items():
                self._put("past", {"repository": repository, "kind": kind, "day": day}, {"number": number}, greatest)
        self.connection.execute("UPDATE repositories SET past_until = ? WHERE id = ?", (until, repository))

    # ------------------------------------------------------------------------ events and attention

    def cursor(self, repository, source):
        return self.value("SELECT at FROM cursors WHERE repository = ? AND source = ?", repository, source)

    def save_activity(self, repository, source, events, waiting, until):
        """What happened in the issues or in the pull requests, and up to when it is now known.

        ``waiting`` gives, for each issue or pull request that was read, what waits for you or None.
        """
        for event in events:
            keys = {"repository": repository, "url": event.pop("url")}
            self._put("events", keys, event, latest)
        for url, item in waiting.items():
            self.connection.execute("DELETE FROM attention WHERE url = ? AND kind = 'waiting'", (url,))
            if item:
                self._add_attention("waiting", item)
        self._put("cursors", {"repository": repository, "source": source}, {"at": until}, latest)

    def replace_attention(self, kind, items, repository=None):
        """The complete list of one kind, for everything or for one repository."""
        self.connection.execute(
            "DELETE FROM attention WHERE kind = ? AND repository IS coalesce(?, repository)", (kind, repository)
        )
        for item in items:
            self._add_attention(kind, item)

    def _add_attention(self, kind, item):
        self.connection.execute(
            "INSERT OR REPLACE INTO attention(url, kind, repository, name, title, actor, at) VALUES(?,?,?,?,?,?,?)",
            (item["url"], kind, item["repository"], item["name"], item["title"], item["actor"], item["at"]),
        )

    def attention(self):
        """What was not set aside since it last changed, the most recent first."""
        return self.rows(
            "SELECT a.*, notified FROM attention a LEFT JOIN marks USING(url)"
            " WHERE done IS NULL OR done < a.at ORDER BY a.at DESC"
        )

    def mark(self, column, items):
        """Remembers that items were set aside (“done”) or “notified”, as they are now."""
        with self.writing():
            for item in items:
                self._put("marks", {"url": item["url"]}, {column: item["at"]}, greatest)

    # ------------------------------------------------------------------------ runs

    def save_run(self, started, finished, login, followed, collected, problem, failures):
        with self.writing():
            run = self.connection.execute(
                "INSERT INTO runs(started, finished, login, followed, collected, problem) VALUES(?,?,?,?,?,?)",
                (started, finished, login, followed, collected, problem),
            ).lastrowid
            self.connection.executemany(
                "INSERT INTO failures VALUES(?, ?, ?, ?)", [(run, *failure) for failure in failures]
            )
            self.connection.execute("DELETE FROM runs WHERE id <= ?", (run - KEPT_RUNS,))
            self.connection.execute("DELETE FROM failures WHERE run <= ?", (run - KEPT_RUNS,))

    def last_run(self):
        found = self.rows("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
        return found[0] if found else None

    def last_success(self):
        """When something was last collected."""
        return self.value("SELECT max(finished) FROM runs WHERE collected > 0")

    def login(self):
        return self.value("SELECT login FROM runs WHERE login IS NOT NULL ORDER BY id DESC LIMIT 1")

    def take_notes(self):
        """What the window must say once."""
        with self.writing():
            found = [row["text"] for row in self.rows("SELECT text FROM notes")]
            self.connection.execute("DELETE FROM notes")
        return found

    def add_note(self, text):
        self.connection.execute("INSERT INTO notes VALUES(?)", (text,))


def is_damaged(error):
    """Whether the file itself is unreadable, and not only busy or out of reach."""
    return type(error) is sqlite3.DatabaseError


def set_aside(path):
    """Renames a damaged file, which is never deleted. Returns its new place."""
    kept = path.with_name(f"{path.stem}-damaged-{utc_now():%Y%m%d-%H%M%S}{path.suffix}")
    os.replace(path, kept)
    for suffix in ("-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            os.replace(f"{path}{suffix}", f"{kept}{suffix}")
    return kept


def open_history(path=None):
    """Opens the history, whatever its state: new, of version 2.0, or damaged."""
    from . import legacy, running

    path = path or config.history_file()
    config.make_folder(path.parent)
    with running.exclusive(path.with_suffix(".lock")):
        notes = []
        if not path.exists() and config.HISTORY_OF_2_0.exists():
            notes += legacy.take_over(config.HISTORY_OF_2_0, path)
        try:
            store = Store(path)
        except sqlite3.DatabaseError as error:
            if not is_damaged(error):
                raise
            kept = set_aside(path)
            notes.append(f"The history could not be read any more. A new one was started; the old file is kept: {kept}")
            store = Store(path)
        for note in notes:
            store.add_note(note)
        return store
