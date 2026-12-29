"""The history, in an SQLite file. NULL and missing rows are unknown, which is never zero.

Two rules keep the history right whatever happens:
- a known value is never replaced by an unknown one, nor a day of traffic by a smaller one;
- everything read about a repository is written in one transaction.
"""

import contextlib
import functools
import os
import re
import sqlite3
from datetime import date, datetime, timezone

VERSION = 1
# The kinds of values. SQLite refuses everything else, from wherever it comes: what is read is always usable.
# Adding no day makes 2 March of 30 February: without it, older versions of SQLite accept 30 February.
DOMAINS = {
    "DAY": "TEXT CHECK({0} IS date({0}, '+0 days') AND coalesce({0}, '2000') BETWEEN '1970' AND '2100')",
    "MOMENT": "TEXT CHECK({0} IS strftime('%Y-%m-%dT%H:%M:%SZ', {0}, '+0 days')"
    " AND coalesce({0}, '2000') BETWEEN '1970' AND '2100')",
    "NUMBER": "INTEGER CHECK({0} IS NULL OR (typeof({0}) = 'integer' AND {0} >= 0))",
    "WORDS": "TEXT CHECK(typeof({0}) IN ('text', 'null'))",
    "NAME": "TEXT CHECK({0} GLOB '?*/?*' AND NOT {0} GLOB '*[^-A-Za-z0-9._/]*')",  # owner/name
    "ADDRESS": "TEXT CHECK({0} GLOB 'https://github.com/*')",
    "OWNER": "INTEGER REFERENCES repositories(id) ON DELETE CASCADE",  # nothing is kept without its repository
}
TABLES = """
CREATE TABLE repositories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,  -- never given again to another one
  github_id NUMBER UNIQUE,       -- of GitHub: it survives a change of name or of owner
  node_id WORDS,                 -- the same, for GraphQL
  name NAME NOT NULL,
  description WORDS,
  created DAY,
  private NUMBER NOT NULL DEFAULT 0,
  fork NUMBER NOT NULL DEFAULT 0,
  archived NUMBER NOT NULL DEFAULT 0,
  permission WORDS,              -- yours: ADMIN, MAINTAIN, WRITE, TRIAGE or READ
  branch WORDS,                  -- default branch, and its last commit
  head WORDS,
  choice NUMBER,                 -- your choice: 1 is followed, 0 is not, NULL leaves it to the preferences
  gone DAY,                      -- since when GitHub does not know it any more
  no_traffic WORDS               -- why its traffic cannot be read; empty if it can
);
CREATE TABLE names(              -- the former names
  name NAME PRIMARY KEY COLLATE NOCASE,
  repository OWNER NOT NULL
) WITHOUT ROWID;
CREATE TABLE traffic(
  repository OWNER, day DAY,
  views NUMBER, visitors NUMBER, clones NUMBER, cloners NUMBER,
  views_read MOMENT, clones_read MOMENT,  -- a day is final once read a full day after its end
  PRIMARY KEY(repository, day)
) WITHOUT ROWID;
CREATE TABLE windows(            -- the different visitors and cloners of the last 14 days
  repository OWNER, day DAY, visitors NUMBER, cloners NUMBER,
  PRIMARY KEY(repository, day)
) WITHOUT ROWID;
CREATE TABLE counts(             -- totals read on this day; downloads include the deleted files
  repository OWNER, day DAY,
  stars NUMBER, watchers NUMBER, forks NUMBER, issues NUMBER, pulls NUMBER, downloads NUMBER,
  PRIMARY KEY(repository, day)
) WITHOUT ROWID;
CREATE TABLE past(               -- dated events recovered from GitHub: “stars”, “issues”, “issues closed”…
  repository OWNER, kind WORDS, day DAY, number NUMBER NOT NULL,
  PRIMARY KEY(repository, kind, day)
) WITHOUT ROWID;
CREATE TABLE recovered(          -- up to which day the past of “stars”, “forks”, “issues” or “pulls” is complete
  repository OWNER, kind WORDS, until DAY,
  too_many NUMBER,               -- how many there are, if this is why the past was not read
  PRIMARY KEY(repository, kind)
) WITHOUT ROWID;
CREATE TABLE releases(
  repository OWNER, tag WORDS, name WORDS NOT NULL, day DAY NOT NULL,
  PRIMARY KEY(repository, tag)
) WITHOUT ROWID;
CREATE TABLE assets(             -- total downloads of each file, only when they change
  repository OWNER, asset NUMBER, day DAY, tag WORDS, name WORDS, downloads NUMBER NOT NULL,
  PRIMARY KEY(repository, asset, day)
) WITHOUT ROWID;
CREATE TABLE sources(            -- totals of the last 14 days, only when they change; one empty name: nobody came
  repository OWNER, kind TEXT CHECK(kind IN ('referrer', 'page')), day DAY, name WORDS,
  views NUMBER NOT NULL, visitors NUMBER NOT NULL,
  PRIMARY KEY(repository, kind, day, name)
) WITHOUT ROWID;
CREATE TABLE events(             -- what others did
  repository OWNER, url ADDRESS, kind TEXT NOT NULL CHECK(kind IN ('issue', 'pull', 'comment', 'review')),
  title WORDS NOT NULL, actor WORDS NOT NULL, at MOMENT NOT NULL, text WORDS,
  PRIMARY KEY(repository, url)
) WITHOUT ROWID;
CREATE TABLE attention(
  url ADDRESS, kind TEXT CHECK(kind IN ('review', 'assigned', 'failed', 'waiting')),
  repository OWNER, name NAME NOT NULL, title WORDS NOT NULL, actor WORDS, at MOMENT NOT NULL,
  PRIMARY KEY(url, kind)
) WITHOUT ROWID;
CREATE TABLE marks(url ADDRESS PRIMARY KEY, done MOMENT, notified MOMENT) WITHOUT ROWID;
CREATE TABLE cursors(            -- up to when each source was read
  repository OWNER, source WORDS, at MOMENT NOT NULL,
  PRIMARY KEY(repository, source)
) WITHOUT ROWID;
CREATE TABLE runs(
  id INTEGER PRIMARY KEY, started MOMENT NOT NULL, finished MOMENT NOT NULL,
  login WORDS, followed NUMBER, collected NUMBER, problem WORDS
);
CREATE TABLE failures(run NUMBER, name WORDS, what WORDS, reason WORDS);
CREATE TABLE notes(text WORDS);  -- what the window must say once
"""
SCHEMA = re.sub(
    rf"(\w+) ({'|'.join(DOMAINS)})\b", lambda found: f"{found[1]} {DOMAINS[found[2]].format(found[1])}", TABLES
)

# What belongs to a repository, and how two histories are joined: the columns that identify a row,
# then those where the greatest value is kept.
HISTORY = {
    "traffic": ("day", "views visitors clones cloners views_read clones_read"),
    "windows": ("day", "visitors cloners"),
    "counts": ("day", "stars watchers forks issues pulls downloads"),
    "past": ("kind day", "number"),
    "recovered": ("kind", "until too_many"),
    "releases": ("tag", "name day"),
    "assets": ("asset day", "tag name downloads"),
    "sources": ("kind day name", "views visitors"),
    "events": ("url", "kind title actor at text"),
}
KEPT_RUNS = 400


class TooRecent(Exception):
    """The file was made by a later version of the program."""

    def __str__(self):
        return (
            "The history was made by a later version of this program. Update the program: see Menu › About."
            " The history was not changed."
        )


class Damaged(sqlite3.DatabaseError):
    """What is wrong in a file, in our own words: those of SQLite change with its version."""


def is_damaged(error):
    """Whether the file itself is unreadable, and not only busy or out of reach."""
    if type(error) is sqlite3.OperationalError:  # what a copy says of an unreadable file, with Python 3.9
        return str(error).endswith(("malformed", "is not a database"))
    return type(error) in (sqlite3.DatabaseError, Damaged)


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


def structure(connection):
    """{table: its columns}"""
    tables = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    return {name: [row[1] for row in connection.execute(f"PRAGMA table_info({name})")] for (name,) in tables.fetchall()}


@functools.cache
def expected():
    """The structure of a history of this version."""
    with contextlib.closing(sqlite3.connect(":memory:")) as model:
        model.executescript(SCHEMA)
        return structure(model)


class Store:
    """The open file. Rows are read by the name of their columns.

    Without ``create``, a file that holds nothing is not a history: SQLite would open it as an empty one.
    """

    def __init__(self, path, create=True):
        self.path, self.create = path, create
        self.connection = sqlite3.connect(path, timeout=20, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.text_factory = functools.partial(str, encoding="utf-8", errors="replace")
        try:
            self._prepare()
            self.file = os.stat(path).st_ino
        except BaseException:
            self.close()
            raise

    def _prepare(self):
        version = self.value("PRAGMA user_version")
        if version > VERSION:
            raise TooRecent
        if version == 0 and not self.create:
            raise Damaged("it holds no history")
        if self.rows("PRAGMA quick_check(1)")[0][0] != "ok":  # also a value that is not of its domain
            raise Damaged("it is damaged")
        self.connection.execute("PRAGMA journal_mode = WAL")  # who reads does not wait for who writes
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self.connection.execute("PRAGMA foreign_keys = ON")
        if version == 0:
            self.connection.executescript(f"BEGIN IMMEDIATE; {SCHEMA} PRAGMA user_version = {VERSION}; COMMIT;")
        present = structure(self.connection)
        if any(set(columns) - set(present.get(table, ())) for table, columns in expected().items()):
            raise Damaged("it is not complete")
        if self.rows("PRAGMA foreign_key_check"):
            raise Damaged("it holds figures of nobody")

    def close(self):
        self.connection.close()

    def is_current(self):
        """Whether the file is still the one that was opened: a damaged history is replaced by a copy."""
        try:
            return os.stat(self.path).st_ino == self.file
        except OSError:
            return False

    def copy_to(self, path):
        """A complete copy in one file, even while a collection is writing."""
        with contextlib.closing(sqlite3.connect(path)) as copy:
            self.connection.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")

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
        if not self.value("SELECT 1 FROM repositories WHERE id = ?", asked_as):
            asked_as = None  # or another program has just joined them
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
        """GitHub also answers 0 for these days, and the old version stored it."""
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
        self.connection.execute("DELETE FROM repositories WHERE id = ?", (identifier,))

    def choose(self, identifier, followed):
        with self.writing():
            self.connection.execute("UPDATE repositories SET choice = ? WHERE id = ?", (int(followed), identifier))

    def mark_gone(self, identifier, day):
        self.connection.execute("UPDATE repositories SET gone = coalesce(gone, ?) WHERE id = ?", (day, identifier))
        self.connection.execute("DELETE FROM attention WHERE repository = ?", (identifier,))  # nothing leads there

    # ------------------------------------------------------------------------ figures

    def save_traffic(self, repository, kind, different, lines, read_at):
        """Views or clones of each day, as (day, number, people), and the different people of the last 14 days."""
        people = {"views": "visitors", "clones": "cloners"}[kind]
        created = self.repository(repository)["created"] or ""
        for day, number, uniques in lines:
            if day >= created or number:  # GitHub also answers 0 for the days before the creation
                self._put(
                    "traffic",
                    {"repository": repository, "day": day},
                    {kind: number, people: uniques, f"{kind}_read": read_at},
                    greatest,
                )
        self._put("windows", {"repository": repository, "day": read_at[:10]}, {people: different}, latest)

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
        if removed > 0:  # the old version did not keep the count of each file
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
        """Where visitors come from, or what they read: a new snapshot only if it changed.

        Nobody came is an answer too, kept as one line without a name.
        """
        self._put("cursors", {"repository": repository, "source": kind}, {"at": f"{day}T00:00:00Z"}, latest)
        before = {(row["name"], row["views"], row["visitors"]) for row in self.sources(repository, kind)}
        if before == set(rows):
            return
        self.connection.execute(
            "DELETE FROM sources WHERE repository = ? AND kind = ? AND day = ?", (repository, kind, day)
        )
        for name, views, visitors in rows or [("", 0, 0)]:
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
            " WHERE repository = ? AND kind = ? AND name != ''"
            "   AND day = (SELECT max(day) FROM sources l WHERE l.repository = s.repository AND l.kind = s.kind)"
            " ORDER BY views DESC, name",
            repository, kind,
        )  # fmt: skip

    def sources_read(self, repository, kind):
        """The last day when the sources were read; that of the last snapshot in an imported history."""
        read = (self.cursor(repository, kind) or "")[:10]
        known = self.value("SELECT max(day) FROM sources WHERE repository = ? AND kind = ?", repository, kind)
        return max(read, known or "")

    # ------------------------------------------------------------------------ the past

    def past_missing(self, repository, kind, yesterday):
        """Since when the dated events of a kind must be read: None if nothing is missing, "" for everything."""
        until = self.value("SELECT until FROM recovered WHERE repository = ? AND kind = ?", repository, kind)
        if not until:
            return ""
        counted = self.value(
            f"SELECT count({kind}) FROM counts WHERE repository = ? AND day > ? AND day <= ?",
            repository, until, yesterday,
        )  # fmt: skip
        return until if counted < (date.fromisoformat(yesterday) - date.fromisoformat(until)).days else None

    def save_past(self, repository, numbers, kind, until):
        """The dated events of a kind: {kind or “kind closed”: {day: number}}. A star taken back was still given."""
        for name, by_day in numbers.items():
            for day, number in by_day.items():
                self._put("past", {"repository": repository, "kind": name, "day": day}, {"number": number}, greatest)
        self._put("recovered", {"repository": repository, "kind": kind}, {"until": until}, latest)

    def refuse_past(self, repository, kind, number):
        """There are too many events to read them all."""
        self._put("recovered", {"repository": repository, "kind": kind}, {"too_many": number}, latest)

    # ------------------------------------------------------------------------ events and attention

    def cursor(self, repository, source):
        return self.value("SELECT at FROM cursors WHERE repository = ? AND source = ?", repository, source)

    def save_complete(self, repository, now):
        """It was read to the end."""
        self._put("cursors", {"repository": repository, "source": "everything"}, {"at": now}, latest)

    def last_complete(self):
        """{repository: when it was last read to the end}"""
        return dict(self.rows("SELECT repository, at FROM cursors WHERE source = 'everything'"))

    def save_activity(self, repository, source, events, waiting, until):
        """What happened in the issues or in the pull requests, and up to when it is now known.

        ``waiting`` gives, for each issue or pull request that was read, what waits for you or None.
        """
        for event in events:
            keys = {"repository": repository, "url": event.pop("url")}
            self._put("events", keys, event, latest)
        self.remove_waiting(waiting)
        self.add_attention("waiting", filter(None, waiting.values()))
        if until:
            self._put("cursors", {"repository": repository, "source": source}, {"at": until}, latest)

    def remove_waiting(self, addresses):
        self.connection.executemany(
            "DELETE FROM attention WHERE url = ? AND kind = 'waiting'", [(url,) for url in addresses]
        )

    def replace_attention(self, kind, items, repository=None):
        """The complete list of one kind, for everything or for one repository."""
        self.connection.execute(
            "DELETE FROM attention WHERE kind = ? AND repository IS coalesce(?, repository)", (kind, repository)
        )
        self.add_attention(kind, items)

    def add_attention(self, kind, items):
        self.connection.executemany(
            "INSERT OR REPLACE INTO attention(url, kind, repository, name, title, actor, at)"
            " VALUES(:url, :kind, :repository, :name, :title, :actor, :at)",
            [{**item, "kind": kind} for item in items],
        )

    def waiting(self, repository):
        """The addresses of what waits for an answer in a repository."""
        return [
            row["url"]
            for row in self.rows("SELECT url FROM attention WHERE kind = 'waiting' AND repository = ?", repository)
        ]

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

    def bring_back(self, items):
        """The contrary of setting them aside."""
        with self.writing():
            self.connection.executemany("UPDATE marks SET done = NULL WHERE url = ?", [(i["url"],) for i in items])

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

    def last_failures(self):
        """What the last collection could not read, as (name, what, reason)."""
        return self.rows("SELECT name, what, reason FROM failures WHERE run = (SELECT max(id) FROM runs)")

    def last_success(self):
        """When a repository was last read to its end."""
        return self.value("SELECT finished FROM runs WHERE collected > 0 ORDER BY id DESC LIMIT 1")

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
