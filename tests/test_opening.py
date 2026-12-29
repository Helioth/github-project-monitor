"""The daily copies of the history, and what happens to a history that is damaged, whoever finds it and when."""

import contextlib
import os
import shutil
import sqlite3
import threading
import unittest
from datetime import timedelta
from unittest import mock

from helpers import TestCase, d, full_disk

from gpm import config, figures, opening, running
from gpm.opening import copies, make_copy, open_history
from gpm.store import Damaged, Store, TooRecent

TODAY = d("2026-06-15")
READ = "2026-06-15T08:00:00Z"


class Copies(TestCase):
    def setUp(self):
        super().setUp()
        self.path = config.history_file()

    def open(self, **options):
        opened = open_history(**options)
        self.addCleanup(opened.close)
        return opened

    def fill(self, *names, views=12, history=None):
        history = history or self.open()
        with history.writing():
            for name in names:
                facts = {"github_id": len(name) * 100 + ord(name[-1]), "node_id": name, "name": f"octo/{name}"}
                number = history.save_repository({**facts, "created": "2026-01-01"})
                history.save_traffic(number, "views", 1, [("2026-06-10", views, 1)], READ)
                history.save_counts(number, "2026-06-10", {"stars": views})
        return history

    def views(self, history=None):
        rows = (history or self.open()).rows(
            "SELECT name, views FROM traffic JOIN repositories ON id = repository ORDER BY name"
        )
        return {row["name"].split("/")[1]: row["views"] for row in rows}

    def damage(self):
        """Loses the page that says which repositories there are (H1). SQLite must see it."""
        with sqlite3.connect(self.path) as history:
            history.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            page = history.execute("SELECT rootpage FROM sqlite_master WHERE name = 'repositories'").fetchone()[0]
            size = history.execute("PRAGMA page_size").fetchone()[0]
        history.close()
        with open(self.path, "r+b") as file:
            file.seek((page - 1) * size)
            file.write(bytes(size))

    def damage_unseen(self, path=None):
        """A value that cannot be read, in a table that lost its rules: SQLite finds nothing wrong."""
        with sqlite3.connect(path or self.path) as history:
            history.execute("CREATE TABLE other AS SELECT * FROM counts")
            history.execute("DROP TABLE counts")
            history.execute("ALTER TABLE other RENAME TO counts")
            history.execute("UPDATE counts SET day = 'someday'")
            self.assertEqual(history.execute("PRAGMA quick_check").fetchone()[0], "ok")
        history.close()

    def kept(self):
        return sorted(config.data_folder().glob("history-damaged-*.sqlite3"))


class Making(Copies):
    def test_one_a_day_and_one_that_is_a_week_old(self):
        history = self.fill("tool")
        for number in range(40):
            for _ in range(2):  # the second collection of a day makes no copy
                make_copy(history, TODAY + timedelta(days=number))
            ages = [number - (day - TODAY).days for day, _ in copies(self.path)]
            self.assertEqual(ages[0], 0)
            self.assertLessEqual(len(ages), 3)
            if number >= 7:
                self.assertTrue(any(7 <= age <= 14 for age in ages), ages)
        make_copy(history, TODAY + timedelta(days=90))
        self.assertEqual([(day - TODAY).days for day, _ in copies(self.path)], [90, 39])
        files = {file.name for file in config.data_folder().iterdir()}
        self.assertEqual(
            files - {"history.sqlite3-shm", "history.sqlite3-wal"}, {"backups", "history.lock", "history.sqlite3"}
        )

    def test_a_copy_that_is_not_good_replaces_nothing(self):
        history = self.fill("tool")
        make_copy(history, TODAY - timedelta(days=9))
        make_copy(history, TODAY - timedelta(days=1))
        before = [file for _, file in copies(self.path)]
        self.damage_unseen()
        with self.assertRaisesRegex(Damaged, "cannot be read again"):
            make_copy(history, TODAY)
        full = sqlite3.OperationalError("database or disk is full")
        with mock.patch.object(Store, "copy_to", side_effect=full), self.assertRaises(sqlite3.OperationalError):
            make_copy(history, TODAY)
        self.assertEqual([file for _, file in copies(self.path)], before)

    def test_while_the_window_writes(self):
        history, stop, written = self.fill("tool"), threading.Event(), []

        def write():
            window = open_history()
            while not stop.is_set() or len(written) < 50:
                number = len(written)
                window.mark("done", [{"url": f"https://github.com/{number}", "at": READ}])
                written.append(number)
            window.close()

        thread = threading.Thread(target=write)
        thread.start()
        for number in range(8):
            make_copy(history, TODAY + timedelta(days=number))
        stop.set()
        thread.join()
        self.assertEqual(history.value("SELECT count(*) FROM marks"), len(written), "something was not written")
        for _, file in copies(self.path):
            copy = Store(file)
            self.assertEqual(self.views(copy), {"tool": 12})
            copy.close()


class Replacing(Copies):
    def test_the_last_good_copy_takes_the_place_of_a_damaged_history(self):  # H1, H3
        history = self.fill("zebra", "mango", views=5)
        make_copy(history, TODAY - timedelta(days=8))
        self.fill("apple", views=7, history=history)
        make_copy(history, TODAY)
        self.fill("late", history=history)
        history.close()
        self.damage()
        damaged = self.path.read_bytes()
        again = self.open()
        self.assertEqual(self.views(again), {"apple": 7, "mango": 5, "zebra": 5})
        [note] = again.take_notes()
        self.assertIn("The history was damaged: the copy of 15 Jun 2026 took its place.", note)
        self.assertIn("reads again what is missing since then (of the traffic, the last 14 days)", note)
        self.assertEqual([file.read_bytes() for file in self.kept()], [damaged])
        self.assertIn(str(self.kept()[0]), note)
        again.close()
        self.assertEqual(self.open().take_notes(), [], "it is said once")

        copies(self.path)[0][1].write_bytes(b"damaged too" * 900)
        again.close()
        self.path.write_bytes(damaged)
        self.kept()[0].unlink()
        again = self.open()
        self.assertEqual(self.views(again), {"mango": 5, "zebra": 5}, "the older copy")
        self.assertIn("the copy of 7 Jun 2026", again.take_notes()[0])
        self.assertEqual(copies(self.path)[0][1].read_bytes(), b"damaged too" * 900, "copies are never changed")

    def test_without_a_good_copy_a_new_one_is_started(self):
        config.make_folder(self.path.parent / opening.FOLDER)
        for path in (self.path, self.path.parent / opening.FOLDER / "history-2026-06-14.sqlite3"):
            path.write_bytes(b"damaged" * 1000)
        again = self.open()
        self.assertEqual(again.repositories(), [])
        [note] = again.take_notes()
        self.assertIn("damaged, and there is no good copy of it. A new one was started. The damaged file is kept", note)
        self.assertEqual([file.read_bytes() for file in self.kept()], [b"damaged" * 1000])

    def test_what_sqlite_does_not_see(self):
        """It is found by who reads everything. The file is only replaced if a copy proves that it is at fault."""
        history = self.fill("tool")
        history.close()
        self.damage_unseen()
        suspect = self.open(thorough=True)
        self.assertEqual(self.views(suspect), {"tool": 12}, "maybe the program is wrong, and not the history")
        self.assertEqual((suspect.take_notes(), self.kept()), ([], []))
        suspect.close()
        config.make_folder(self.path.parent / opening.FOLDER)
        good = Store(self.path.parent / opening.FOLDER / "history-2026-06-14.sqlite3")
        self.fill("tool", views=9, history=good).close()
        again = self.open(thorough=True)
        figures.load(again, {**config.load(), "accounts": {"octo": True}})
        self.assertEqual(self.views(again), {"tool": 9})
        self.assertEqual(len(self.kept()), 1)

    def test_a_missing_or_empty_history_is_replaced_too(self):
        make_copy(self.fill("tool"), TODAY)
        for lose in (self.path.unlink, lambda: self.path.write_bytes(b"")):
            lose()
            again = self.open()
            self.assertEqual(self.views(again), {"tool": 12})
            self.assertIn("The history was missing: the copy of 15 Jun 2026 took its place", again.take_notes()[0])
            again.close()
        self.assertEqual(self.kept(), [])

    def without_any_table(self, path):
        path.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as nothing:
            nothing.execute("VACUUM")

    def test_a_file_without_a_history_is_not_one(self):  # I1
        """SQLite opens it, as an empty database: neither a copy nor the history itself."""
        history = self.fill("tool", views=5)
        make_copy(history, TODAY - timedelta(days=3))
        self.fill("tool", views=9, history=history)
        make_copy(history, TODAY)
        history.close()
        last = copies(self.path)[0][1]
        damaged = lambda path: path.write_bytes(b"damaged" * 1000)  # noqa: E731
        for name, spoil in {
            "empty": lambda path: path.write_bytes(b""),
            "one byte": lambda path: path.write_bytes(b"\n"),
            "no table": self.without_any_table,
        }.items():
            for file, is_history in ((self.path, True), (last, False)):
                good = file.read_bytes() if file == last else None
                with self.subTest(name, history=is_history):
                    (spoil if is_history else damaged)(self.path)
                    if not is_history:
                        spoil(last)
                    again = self.open()
                    self.assertEqual(self.views(again), {"tool": 9 if is_history else 5})
                    [note] = again.take_notes()
                    self.assertIn(f"the copy of {15 if is_history else 12} Jun 2026 took its place", note)
                    again.close()
                if good:
                    last.write_bytes(good)

    def test_a_missing_history_without_any_good_copy(self):  # I1
        """Without copies there was never a history: this is a first start, and there is nothing to say."""
        self.assertEqual(self.open().take_notes(), [])
        self.path.unlink()
        config.make_folder(self.path.parent / opening.FOLDER)
        (self.path.parent / opening.FOLDER / "history-2026-06-14.sqlite3").write_bytes(b"damaged" * 1000)
        self.assertEqual(
            self.open().take_notes(),
            ["The history was missing, and there is no good copy of it. A new one was started."],
        )

    def test_a_copy_of_a_later_version(self):
        history = self.fill("tool")
        make_copy(history, TODAY - timedelta(days=8))
        make_copy(history, TODAY)
        history.close()
        with sqlite3.connect(copies(self.path)[0][1]) as later:
            later.execute("PRAGMA user_version = 99")
        later.close()
        self.damage()
        before = self.path.read_bytes()
        with self.assertRaisesRegex(TooRecent, "Update the program"):
            open_history()
        self.assertEqual((self.path.read_bytes(), self.kept()), (before, []), "nothing is changed")

    def test_a_disk_that_is_full_changes_nothing(self):
        history = self.fill("tool")
        make_copy(history, TODAY)
        history.close()
        self.damage()
        with open(self.path, "ab") as file:
            file.write(bytes(100_000))  # longer than its copy: there is room for this one only
        before = self.path.read_bytes()
        for size in 0, 4096, len(before) - 50_000, len(before) - 1:
            with self.subTest(size=size), full_disk(size), self.assertRaises((OSError, sqlite3.OperationalError)):
                open_history()
            self.assertEqual((self.path.read_bytes(), self.kept()), (before, []))
        self.assertEqual(self.views(), {"tool": 12})
        self.assertEqual([file.read_bytes() for file in self.kept()], [before])

    def test_a_new_history_is_complete_or_absent(self):
        """The disk has room for what SQLite writes first in its journal, and not for the history itself."""
        write, enough = Store.writing, contextlib.ExitStack()

        @contextlib.contextmanager
        def nearly(store):
            with write(store):
                yield
            enough.enter_context(full_disk(8192))

        with enough, mock.patch.object(Store, "writing", nearly), self.assertRaises(sqlite3.OperationalError):
            open_history()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.open().take_notes(), [], "nothing was damaged")

    def test_what_the_former_history_was_writing_is_not_added(self):
        """The -wal file of the damaged history stays when a program is killed. SQLite would add it to the new one."""
        history = self.fill("tool")
        make_copy(history, TODAY)
        history.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.fill("tool", "late", views=99, history=history)
        wal = self.path.with_name(f"{self.path.name}-wal")
        killed = self.path.read_bytes(), wal.read_bytes()
        self.assertGreater(len(killed[1]), 4000)
        history.close()
        self.path.write_bytes(killed[0])
        self.damage()
        wal.write_bytes(killed[1])
        self.replace(Store, "_prepare", self.failing_once(Store._prepare))  # the -wal file may hide the damage
        again = self.open()
        self.assertEqual(self.views(again), {"tool": 12})
        self.assertEqual(self.kept()[0].with_name(f"{self.kept()[0].name}-wal").read_bytes(), killed[1])

    @staticmethod
    def failing_once(prepare):
        failed = []

        def answer(store):
            if not failed:
                failed.append(store)
                raise Damaged
            prepare(store)

        return answer

    def test_who_still_has_the_damaged_file_open_does_not_harm_the_new_one(self):
        old = self.fill("tool")
        make_copy(old, TODAY)
        self.damage()
        new = self.open()
        self.assertFalse(old.is_current())
        self.assertTrue(new.is_current())
        self.fill("late", history=new)
        old.mark("done", [{"url": "https://github.com/x", "at": READ}])
        old.close()  # SQLite removes the -wal file of a history that nobody uses any more: not that of the new one
        self.fill("later", history=new)
        other = self.open()
        self.assertEqual(self.views(other), {"late": 12, "later": 12, "tool": 12})
        self.assertEqual(other.value("PRAGMA integrity_check"), "ok")
        self.assertEqual(other.value("SELECT count(*) FROM marks"), 0)

    def test_found_by_several_programs_at_once(self):
        make_copy(self.fill("tool"), TODAY)
        self.damage()
        children = [self.child(lambda: self.views() == {"tool": 12} or os._exit(3)) for _ in range(6)]
        self.assertEqual([os.waitpid(child, 0)[1] for child in children], [0] * 6)
        self.assertEqual(len(self.kept()), 1)
        self.assertEqual(len(self.open().take_notes()), 1)

    # ------------------------------------------------------------------------ killed

    @staticmethod
    def child(action):
        """Another process, like the collector or the window."""
        child = os.fork()
        if not child:
            try:
                action()
                os._exit(0)
            finally:
                os._exit(4)
        return child

    def killed_at(self, step, action):
        """Runs an action that dies just before or after it moves or copies its nth file. Returns whether it did."""

        def dying(function):
            def answer(*arguments, **options):
                nonlocal step
                step -= 1
                if step == 0:
                    os._exit(9)
                result = function(*arguments, **options)
                step -= 1
                if step == 0:
                    os._exit(9)
                return result

            return answer

        def run():
            for owner, name in ((os, "replace"), (shutil, "copyfile"), (Store, "copy_to"), (Store, "add_note")):
                setattr(owner, name, dying(getattr(owner, name)))
            action()

        return os.waitstatus_to_exitcode(os.waitpid(self.child(run), 0)[1]) == 9

    def test_killed_at_any_moment_of_the_replacement(self):
        history = self.fill("tool", "late")
        make_copy(history, TODAY)
        history.close()
        self.damage()
        good, step = shutil.copytree(self.path.parent, self.folder / "before"), 0
        while True:
            step += 1
            shutil.rmtree(self.path.parent)
            shutil.copytree(good, self.path.parent)
            died = self.killed_at(step, open_history)
            with self.subTest(step=step):
                again = open_history()
                self.assertEqual(self.views(again), {"late": 12, "tool": 12})
                self.assertIn("took its place", " ".join(again.take_notes()), "it was not said")
                self.assertGreaterEqual(len(self.kept()), 1)
                make_copy(again, TODAY + timedelta(days=1))
                again.close()
                self.assertFalse((self.path.parent / "unfinished").exists(), "what was left there is removed")
            if not died:
                break
        self.assertGreater(step, 8)

    def test_killed_at_any_moment_of_a_copy(self):
        history = self.fill("tool")
        make_copy(history, TODAY - timedelta(days=1))
        history.close()
        for step in range(1, 6):
            died = self.killed_at(step, lambda: make_copy(open_history(), TODAY))
            self.assertEqual(died, step < 5)
            for day, file in copies(self.path):
                with self.subTest(step=step, day=day), sqlite3.connect(f"file:{file}?mode=ro", uri=True) as copy:
                    self.assertEqual(copy.execute("SELECT views FROM traffic").fetchall(), [(12,)])
                copy.close()
        make_copy(self.open(), TODAY + timedelta(days=1))
        self.assertEqual([(TODAY - day).days for day, _ in copies(self.path)], [-1, 1])
        self.assertFalse((self.path.parent / "unfinished").exists(), "what was left there is removed")


class Numbers(Copies):
    """The figures of a repository are never given to another one."""

    def test_a_number_is_not_used_twice(self):
        history = self.fill("a", "bb")
        with history.writing():
            history.forget(2)
        self.fill("ccc", history=history)
        self.assertEqual([row["id"] for row in history.repositories()], [1, 3])
        for table in ("traffic", "counts"):
            rows = history.rows(f"SELECT DISTINCT repository FROM {table}")
            self.assertEqual([row["repository"] for row in rows], [1, 3], "the history of the second one stayed")

    def test_figures_of_nobody_are_refused(self):
        history = self.fill("a")
        with self.assertRaises(sqlite3.IntegrityError):
            history.save_counts(7, "2026-06-11", {"stars": 1})
        make_copy(history, TODAY)
        history.connection.execute("PRAGMA foreign_keys = OFF")
        history.save_counts(7, "2026-06-11", {"stars": 1})
        history.close()
        self.assertIn("The history was damaged", self.open().take_notes()[0])

    def test_a_collection_waits_for_who_replaces_the_history(self):
        self.fill("a").close()
        opened = threading.Event()
        thread = threading.Thread(target=lambda: (open_history().close(), opened.set()))
        with running.exclusive(self.path.with_suffix(".lock")):
            thread.start()
            self.assertFalse(opened.wait(0.1))
        self.assertTrue(opened.wait(5))
        thread.join()


if __name__ == "__main__":
    unittest.main()
