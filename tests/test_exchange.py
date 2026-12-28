"""The database of version 2.0, export, import, and files in a bad state."""

import csv
import io
import shutil
import sqlite3
import unittest
import zipfile

import version2
from helpers import TestCase

from gpm import config, exchange, store
from gpm.store import Store, open_history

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
                line = {"timestamp": f"{day}T00:00:00Z", "count": count, "uniques": 1}
                history.save_traffic(number, "views", {"views": [line], "uniques": 1}, READ)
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
        self.assertIn("could not be read", history.take_notes()[0])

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
        self.assertEqual(Store(backup).value("SELECT count(*) FROM traffic"), 2, "the copy made before")

    def test_what_is_done_stays_done(self):
        here, there = self.open(), self.other()
        there.mark("done", [{"url": "https://github.com/x", "at": "2026-06-01"}])
        exchange.export(there, self.folder / "there.zip")
        exchange.merge(here, self.folder / "there.zip")
        self.assertEqual(here.value("SELECT done FROM marks"), "2026-06-01")

    def test_files_that_are_not_histories(self):
        history = self.open()
        (self.folder / "text.zip").write_text("nothing")
        with zipfile.ZipFile(self.folder / "other.zip", "w") as archive:
            archive.writestr("a.txt", "a")
        sqlite3.connect(self.folder / "music.sqlite3").execute("CREATE TABLE songs(title)")
        later = sqlite3.connect(self.folder / "later.sqlite3")
        later.executescript("CREATE TABLE counts(a); PRAGMA user_version = 99")
        for name in ("text.zip", "other.zip", "music.sqlite3", "later.sqlite3", "absent.zip"):
            with self.subTest(name), self.assertRaises(exchange.Unusable):
                exchange.preview(history, self.folder / name)


class Files(Histories):
    def test_damaged_history_is_set_aside(self):  # F3
        history = self.open()
        self.fill(history, 5, "octo/tool", {"2026-06-10": 12})
        history.close()
        config.history_file().write_bytes(b"damaged" * 1000)
        again = self.open()
        self.assertEqual(again.repositories(), [])
        kept = list(config.data_folder().glob("history-damaged-*.sqlite3"))
        self.assertEqual([file.read_bytes() for file in kept], [b"damaged" * 1000])
        self.assertIn(str(kept[0]), again.take_notes()[0])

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
