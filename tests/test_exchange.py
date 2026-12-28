"""The database of version 2.0, export, import, and files in a bad state."""

import contextlib
import csv
import io
import shutil
import sqlite3
import unittest
import zipfile
from unittest import mock

import version2
from helpers import TestCase

from gpm import config, exchange, figures, legacy, store
from gpm.opening import open_history
from gpm.store import Store

READ = "2026-06-15T08:00:00Z"


class Histories(TestCase):
    def open(self, path=None):
        opened = open_history(path)
        self.addCleanup(opened.close)
        return opened

    def other(self, name="other.sqlite3"):
        """The history of another computer."""
        return self.open(self.folder / name)

    @staticmethod
    def fill(history, github_id, name, views, stars=None):
        """``views`` and ``stars`` are {day: number}."""
        with history.writing():
            facts = {"github_id": github_id, "node_id": f"R_{github_id}", "name": name, "created": "2026-01-01"}
            number = history.save_repository(facts)
            for day, count in views.items():
                history.save_traffic(number, "views", 1, [(day, count, 1)], READ)
            for day, count in (stars or {}).items():
                history.save_counts(number, day, {"stars": count})
        return number

    @staticmethod
    def content(history):
        """Everything that counts, without our own numbers."""
        found = {}
        for table in store.HISTORY:
            join = f"SELECT name AS repo, t.* FROM {table} t JOIN repositories ON id = repository"
            if table in ("assets", "releases", "sources"):
                join = join.replace("name AS repo", "repositories.name AS repo")
            rows = [{**dict(row), "repository": row["repo"]} for row in history.rows(join)]
            found[table] = sorted(map(str, rows))
        return found


class Version2(Histories):
    def setUp(self):
        super().setUp()
        version2.create(config.HISTORY_OF_2_0)

    def test_taken_over_at_the_first_opening(self):
        before = config.HISTORY_OF_2_0.read_bytes()
        history = self.open()
        self.assertEqual(config.HISTORY_OF_2_0.read_bytes(), before)
        rows = history.rows("SELECT day, views, visitors, clones, cloners, views_read FROM traffic ORDER BY day, views")
        self.assertEqual(tuple(rows[1]), ("2026-05-01", 7, 3, 1, 1, "2026-06-14T08:20:00Z"))
        self.assertEqual(sum(row["views"] for row in rows), 26)
        self.assertIn("version 2.0 was taken over", history.take_notes()[0])
        self.assertEqual(history.take_notes(), [])
        self.assertEqual([row["choice"] for row in history.repositories()], [1, 1])
        self.assertEqual(history.last_success(), "2026-06-14T08:20:00Z")
        self.assertEqual([tuple(row)[2:5] for row in history.rows("SELECT * FROM events ORDER BY at")],
                         [("issue", "It crashes", "alice"), ("comment", "It crashes", "bob")])  # fmt: skip
        self.assertEqual([row["kind"] for row in history.attention()], ["assigned"])

    def test_refusals_stored_as_zeros_become_unknown(self):
        found = [tuple(row) for row in self.open().rows("SELECT day, downloads, issues, stars, watchers FROM counts")]
        self.assertEqual(
            found,
            [("2026-06-11", 0, 1, 5, None), ("2026-06-12", 540, 1, 5, None),
             ("2026-06-13", None, None, 5, None), ("2026-06-14", 541, 1, 5, None)],
        )  # fmt: skip

    def test_two_names_of_one_repository_are_joined(self):
        history = self.open()
        facts = {"github_id": 5, "node_id": "R_5", "name": "octo/new", "created": "2025-01-01"}
        with history.writing():
            history.save_repository(facts)
            history.save_repository(facts, asked_as=history.find(name="octo/old"))
        self.assertEqual([row["name"] for row in history.repositories()], ["octo/new"])
        rows = history.rows("SELECT day, views, visitors, clones FROM traffic ORDER BY day")
        self.assertEqual(
            [tuple(row) for row in rows],
            [("2026-05-01", 7, 3, 1), ("2026-06-10", 10, 5, 2), ("2026-06-12", 0, 0, 0)],
            "the day before the creation is gone, the others are joined",
        )
        self.assertEqual(history.find(name="octo/old"), history.find(name="octo/new"))

    def test_two_programs_join_them_at_once(self):
        """The preferences look at the account during a collection: the second one finds it already done."""
        history = self.open()
        facts = {"github_id": 5, "node_id": "R_5", "name": "octo/new", "created": "2025-01-01"}
        with history.writing():
            history.save_repository(facts)
            number = history.find(name="octo/old")
            for _program in "window", "collector":
                history.save_repository(facts, asked_as=number)
        self.assertEqual([row["name"] for row in history.repositories()], ["octo/new"])

    def test_downloads_of_files_that_version_2_did_not_name(self):
        history = self.open()
        number = history.find(name="octo/new")
        with history.writing():
            asset = {"id": 1, "name": "a.zip", "download_count": 41}
            release = {"tag_name": "v1", "published_at": "2026-06-01T00:00:00Z", "assets": [asset]}
            self.assertEqual(history.save_releases(number, "2026-06-15", [release]), 541)
            asset["download_count"] = 45
            self.assertEqual(history.save_releases(number, "2026-06-16", [release]), 545)

    def test_unreadable_database_of_version_2(self):
        config.HISTORY_OF_2_0.write_bytes(b"not a database at all, but long enough to be read as one" * 20)
        history = self.open()
        self.assertEqual(history.repositories(), [])
        self.assertIn("could not be read: it is damaged. A new one was started", history.take_notes()[0])
        self.assertTrue(config.HISTORY_OF_2_0.exists())

    def test_odd_databases_of_version_2(self):  # G18
        """Something is always taken over, the window always opens, and what is lost is said."""
        cases = {  # {what is odd: (SQL, lines left out)}
            "date of an event": ("UPDATE events SET created_at = 'yesterday' WHERE event_id = '1'", 1),
            "date of a collection": ("UPDATE collection_runs SET collected_at = 'x' WHERE errors = ''", 1),
            "last collection": ("UPDATE repositories SET last_collected = 'x'", 0),
            "nothing said": ("UPDATE events SET title = NULL, actor = NULL, body = NULL", 0),
            "missing column": ("ALTER TABLE repositories RENAME COLUMN visibility TO vis", 0),
            "negative number": ("UPDATE traffic_daily SET views = -5 WHERE views = 7", 1),
            "word": ("UPDATE snapshots SET stars = 'many' WHERE collected_on = '2026-06-12'", 1),
            "day": ("UPDATE traffic_daily SET day = '2026-13-45' WHERE views = 7", 1),
            "far day": ("UPDATE traffic_daily SET day = '9999-12-31' WHERE views = 7", 1),
            "address": ("UPDATE events SET url = 'file:///etc/passwd' WHERE event_id = '1'", 1),
            "no name": ("UPDATE repositories SET full_name = '' WHERE full_name = 'octo/old'", 1),
        }
        good = config.HISTORY_OF_2_0.read_bytes()
        for number, (label, (change, lost)) in enumerate(cases.items()):
            with self.subTest(label):
                config.HISTORY_OF_2_0.write_bytes(good)
                with contextlib.closing(sqlite3.connect(config.HISTORY_OF_2_0)) as old, old:
                    old.execute(change)
                history = self.open(self.folder / f"new-{number}.sqlite3")
                note = history.take_notes()[0]
                self.assertIn("was taken over", note)
                self.assertEqual(f"except {lost} line" in note, bool(lost), note)
                self.assertGreater(history.value("SELECT count(*) FROM traffic"), 2)
                figures.load(history, config.load())

    def test_database_of_version_1(self):  # G18
        with contextlib.closing(sqlite3.connect(config.HISTORY_OF_2_0)) as old, old:
            for table in ("events", "action_items", "contributors"):
                old.execute(f"DROP TABLE {table}")
        history = self.open()
        self.assertEqual(history.value("SELECT sum(views) FROM traffic"), 26)
        self.assertNotIn("except", history.take_notes()[0])

    def test_a_database_of_version_2_that_was_cut(self):  # H6
        """Nobody knows how many lines were in the part that is lost: no number is said."""
        with contextlib.closing(sqlite3.connect(config.HISTORY_OF_2_0)) as old, old:
            days = [("octo/new", f"{2000 + n // 336}-{n // 28 % 12 + 1:02}-{n % 28 + 1:02}", 1) for n in range(6000)]
            old.executemany("INSERT INTO traffic_daily(full_name, day, views) VALUES(?, ?, ?)", days)
        whole = config.HISTORY_OF_2_0.read_bytes()
        config.HISTORY_OF_2_0.write_bytes(whole[: len(whole) * 2 // 3])
        found = exchange.preview(self.other(), config.HISTORY_OF_2_0)
        self.assertIn("It cannot be read completely: a part will be left out.", str(found))
        history = self.open()
        self.assertIn("was taken over, except a part that could not be read", history.take_notes()[0])
        self.assertGreater(history.value("SELECT count(*) FROM traffic"), 1000)

    def test_a_disk_that_is_full_is_not_a_damaged_database(self):
        full = sqlite3.OperationalError("database or disk is full")
        with mock.patch.object(legacy, "convert", side_effect=full), self.assertRaises(sqlite3.OperationalError):
            open_history()
        self.assertFalse(config.history_file().exists(), "a new history would hide that of version 2.0 for ever")
        self.assertIn("version 2.0 was taken over.", self.open().take_notes()[0])

    def test_imported_later(self):
        shutil.move(config.HISTORY_OF_2_0, self.folder / "old.sqlite3")
        history = self.open()
        self.fill(history, 5, "octo/new", {"2026-06-10": 12, "2026-06-14": 3})
        found = exchange.preview(history, self.folder / "old.sqlite3")
        self.assertEqual((found.days, found.repositories), (7, 2))
        exchange.merge(history, self.folder / "old.sqlite3")
        rows = history.rows("SELECT day, views, visitors FROM traffic WHERE repository = 1 ORDER BY day")
        self.assertEqual(
            [tuple(row) for row in rows], [("2026-06-10", 12, 5), ("2026-06-12", 0, 0), ("2026-06-14", 3, 1)]
        )


class Exchange(Histories):
    def test_export_and_import_elsewhere(self):
        history = self.open()
        self.fill(history, 5, "octo/tool", {"2026-06-10": 12}, {"2026-06-10": 3})
        file = self.folder / "my export.zip"
        exchange.export(history, file)
        with zipfile.ZipFile(file) as archive:
            self.assertEqual(set(archive.namelist()), {exchange.DATABASE, *exchange.TABLES})
            rows = list(csv.DictReader(io.StringIO(archive.read("traffic.csv").decode())))
        self.assertEqual(rows[0]["views"], "12")
        self.assertEqual(rows[0]["clones"], "", "unknown is an empty cell")
        other = self.other()
        self.assertEqual(
            str(exchange.preview(other, file)), "This file adds or completes 1 day of history for 1 repository."
        )
        self.assertEqual(other.repositories(), [], "the preview wrote something")
        exchange.merge(other, file)
        self.assertEqual(self.content(other), self.content(history))

    def test_an_export_during_a_collection_is_of_one_moment(self):
        """The tables say the same as the database, whatever is written meanwhile."""
        history, copy_to = self.open(), store.Store.copy_to
        self.fill(history, 5, "octo/tool", {"2026-06-10": 12})
        self.replace(
            store.Store, "copy_to",
            lambda self_, path: (copy_to(self_, path), self.fill(history, 5, "octo/tool", {"2026-06-11": 7})),
        )  # fmt: skip
        file = self.folder / "export.zip"
        exchange.export(history, file)
        with zipfile.ZipFile(file) as archive:
            days = [row["day"] for row in csv.DictReader(io.StringIO(archive.read("traffic.csv").decode()))]
        self.assertEqual(days, ["2026-06-10"])

    def test_two_computers(self):
        here, there = self.open(), self.other()
        self.fill(here, 5, "octo/tool", {"2026-06-10": 12, "2026-06-11": 1}, {"2026-06-10": 3})
        self.fill(there, 9, "octo/other", {"2026-06-01": 5})
        self.fill(there, 5, "octo/renamed", {"2026-06-10": 7, "2026-06-11": 4, "2026-06-12": 2}, {"2026-06-11": 4})
        for source, name in ((here, "here.zip"), (there, "there.zip")):
            exchange.export(source, self.folder / name)
        found, backup = exchange.merge(here, self.folder / "there.zip")
        self.assertEqual((found.days, found.repositories), (3, 2))
        rows = here.rows("SELECT day, views FROM traffic WHERE repository = 1 ORDER BY day")
        self.assertEqual([tuple(row) for row in rows], [("2026-06-10", 12), ("2026-06-11", 4), ("2026-06-12", 2)])
        once = self.content(here)
        again, _ = exchange.merge(here, self.folder / "there.zip")
        self.assertEqual((again.days, self.content(here)), (0, once), "twice is not the same as once")
        self.assertIn("already", str(again))
        exchange.merge(there, self.folder / "here.zip")
        totals = "SELECT sum(views), sum(visitors), count(*) FROM traffic"
        self.assertEqual(tuple(here.rows(totals)[0]), tuple(there.rows(totals)[0]), "the order matters")
        with contextlib.closing(Store(backup)) as before:
            self.assertEqual(before.value("SELECT count(*) FROM traffic"), 2, "the copy made before")

    def test_what_is_done_stays_done(self):
        here, there = self.open(), self.other()
        there.mark("done", [{"url": "https://github.com/x", "at": "2026-06-01T10:00:00Z"}])
        exchange.export(there, self.folder / "there.zip")
        exchange.merge(here, self.folder / "there.zip")
        self.assertEqual(here.value("SELECT done FROM marks"), "2026-06-01T10:00:00Z")

    def test_an_import_that_brings_no_day(self):  # G19
        here, there = self.open(), self.other()
        for history in (here, there):
            self.fill(history, 5, "octo/tool", {"2026-06-10": 12})
        event = {"url": "https://github.com/octo/tool/issues/1", "kind": "issue", "title": "Hello", "actor": "bob",
                 "at": READ, "text": ""}  # fmt: skip
        with there.writing():
            there.save_sources(1, "referrer", "2026-06-10", [("news.example", 5, 2)])
            there.save_activity(1, "issue", [event], {}, READ)
        exchange.export(there, self.folder / "there.zip")
        found = exchange.preview(here, self.folder / "there.zip")
        self.assertTrue(found)
        self.assertIn("adds details", str(found))
        exchange.merge(here, self.folder / "there.zip")
        self.assertEqual([row["name"] for row in here.sources(1, "referrer")], ["news.example"])
        self.assertEqual(here.value("SELECT count(*) FROM events"), 1)
        self.assertFalse(exchange.preview(here, self.folder / "there.zip"))

    def altered(self, *changes):
        """An export where someone changed something, past the checks of SQLite."""
        there = Store(self.folder / "altered.sqlite3")
        self.fill(there, 5, "octo/tool", {"2026-06-10": 12, "2026-06-11": 4}, {"2026-06-10": 3})
        there.connection.execute("PRAGMA ignore_check_constraints = ON")
        there.connection.execute("PRAGMA foreign_keys = OFF")
        for change in changes:
            there.connection.execute(change)
        there.close()
        return there.path

    def test_a_damaged_or_foreign_file_changes_nothing(self):  # G5
        event = "INSERT INTO events VALUES(1, 'https://github.com/a/b/issues/1', 'issue', 't', 'a', '{}', '')"
        cases = {
            "day": "UPDATE traffic SET day = '2026-13-45' WHERE views = 4",
            "today": "UPDATE traffic SET day = 'now' WHERE views = 4",
            "30 February": "UPDATE counts SET day = '2026-02-30'",
            "far day": "UPDATE counts SET day = '2098-12-31'",
            "nobody": "UPDATE counts SET repository = 7",
            "old day": "UPDATE counts SET day = '0001-01-01'",
            "word": "UPDATE counts SET stars = 'many'",
            "bytes": "UPDATE traffic SET views = x'00ff'",
            "negative": "UPDATE traffic SET views = -5",
            "creation": "UPDATE repositories SET created = 'soon'",
            "reading": "UPDATE traffic SET views_read = 'zzz'",
            "reading on 30 February": "UPDATE traffic SET views_read = '2026-02-30T10:00:00Z'",
            "name": "UPDATE repositories SET name = '-x --upload-pack=touch'",
            "event": event.format("never"),
            "address": event.format(READ).replace("https://github.com/a/b/issues/1", "file:///etc/passwd"),
            "missing table": "DROP TABLE sources",
            "missing column": "ALTER TABLE counts RENAME COLUMN forks TO copies",
            "program": "CREATE VIEW x AS SELECT 1",
        }
        history = self.open()
        self.fill(history, 5, "octo/tool", {"2026-06-01": 1})
        before = self.content(history)
        for label, change in cases.items():
            with self.subTest(label):
                (self.folder / "altered.sqlite3").unlink(missing_ok=True)
                if label == "program":
                    path = self.altered("DROP TABLE sources", change.replace(" x ", " sources "))
                else:
                    path = self.altered(change)
                with self.assertRaisesRegex(exchange.Unusable, "damaged, nothing was imported") as raised:
                    exchange.merge(history, path)
                self.assertNotRegex(str(raised.exception), "CHECK|non-deterministic")  # for people, not for SQLite
                self.assertEqual(self.content(history), before)

    def test_foreign_columns_are_ignored(self):
        path = self.altered("ALTER TABLE repositories ADD COLUMN 'x) VALUES(1);--' TEXT", "CREATE TABLE other(a)")
        history = self.open()
        exchange.merge(history, path)
        self.assertEqual(history.value("SELECT sum(views) FROM traffic"), 16)

    def test_an_archive_that_would_fill_the_disk(self):  # G5
        self.replace(exchange, "LARGEST", 1_000_000)
        with zipfile.ZipFile(self.folder / "bomb.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(exchange.DATABASE, bytes(3_000_000))
        with self.assertRaisesRegex(exchange.Unusable, "too large to be a history"):
            exchange.preview(self.open(), self.folder / "bomb.zip")
        with open(self.folder / "large.sqlite3", "wb") as file:
            file.truncate(3_000_000)
        with self.assertRaisesRegex(exchange.Unusable, "too large to be a history"):
            exchange.preview(self.open(), self.folder / "large.sqlite3")

    def test_files_that_are_not_histories(self):
        history = self.open()
        (self.folder / "text.zip").write_text("nothing")
        with zipfile.ZipFile(self.folder / "other.zip", "w") as archive:
            archive.writestr("a.txt", "a")
        for name, content in (
            ("music", "CREATE TABLE songs(title)"),
            ("later", "CREATE TABLE counts(a); PRAGMA user_version = 99"),
        ):
            with contextlib.closing(sqlite3.connect(self.folder / f"{name}.sqlite3")) as database:
                database.executescript(content)
        (self.folder / "folder").mkdir()
        for name in ("text.zip", "other.zip", "music.sqlite3", "later.sqlite3", "absent.zip", "folder"):
            with self.subTest(name), self.assertRaises(exchange.Unusable):
                exchange.preview(history, self.folder / name)


class Domains(unittest.TestCase):
    def test_a_day_that_does_not_exist_whatever_the_version_of_sqlite(self):  # H4
        """Before it corrected such dates, SQLite gave 30 February back as it was: here it does again."""

        def as_before(question):
            """Its own calculation, but only if something is added to the date."""
            return lambda *values: (
                real.execute(question, values).fetchone()[0] if values[-1] == "+0 days" else values[-1]
            )

        with (
            contextlib.closing(sqlite3.connect(":memory:")) as real,
            contextlib.closing(sqlite3.connect(":memory:")) as old,
        ):
            old.create_function("date", -1, as_before("SELECT date(?, ?)"), deterministic=True)
            old.create_function("strftime", -1, as_before("SELECT strftime(?, ?, ?)"), deterministic=True)
            self.assertEqual(old.execute("SELECT date('2026-02-30')").fetchone()[0], "2026-02-30")
            old.executescript(store.SCHEMA)
            old.execute("INSERT INTO repositories(name, created) VALUES('octo/tool', '2024-02-29')")
            for column, value in (("day", "2026-02-30"), ("views_read", "2026-02-30T10:00:00Z")):
                with self.subTest(column), self.assertRaises(sqlite3.IntegrityError):
                    old.execute(f"INSERT INTO traffic(repository, {column}) VALUES(1, ?)", (value,))
            old.execute("INSERT INTO traffic(repository, day, views_read) VALUES(1, '2026-02-28', ?)", (READ,))

    def test_damage_is_recognised_whatever_the_version_of_python(self):
        for text, damaged in (
            ("database disk image is malformed", True), ("file is not a database", True),
            ("database is locked", False), ("database or disk is full", False),
        ):  # fmt: skip
            with self.subTest(text):
                self.assertEqual(store.is_damaged(sqlite3.OperationalError(text)), damaged)


class Files(Histories):
    def test_empty_file(self):  # F3: what version 2.0 left after a click
        config.make_folder(config.data_folder())
        config.history_file().touch()
        self.assertEqual(self.open().attention(), [])

    def test_later_version(self):
        history = self.open()
        history.connection.execute("PRAGMA user_version = 99")
        history.close()
        with self.assertRaises(store.TooRecent):
            open_history()

    def test_only_the_user_can_read_the_folder(self):
        self.open()
        self.assertEqual(config.data_folder().stat().st_mode & 0o777, 0o700)

    def test_settings_of_the_wrong_kind(self):
        config.write(config.settings_file(), '{"theme": 3, "private": true, "unknown": 1, "clones": []}')
        found = config.load()
        self.assertEqual((found["theme"], found["private"], found["clones"]), ("system", True, {}))
        self.assertNotIn("unknown", found)
        config.write(config.settings_file(), "{damaged")
        self.assertEqual(config.load(), config.DEFAULTS)


if __name__ == "__main__":
    unittest.main()
