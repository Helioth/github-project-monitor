"""What the window shows while something is going on, whoever started it. Needs a display: see run_tests.sh."""

import json
import os
import subprocess
import sys
import threading
import time
from unittest import mock

import gi
import invented
from fake_github import issue
from helpers import ROOT
from windows import Windows, dialogs, every, find_button, pixels, resize, settle, setUpModule, wait  # noqa: F401

from gpm import clones, config, exchange, running, scale, update
from gpm import window as module
from gpm.choices import OtherRepository
from gpm.gtk import GLib, Gtk
from gpm.opening import open_history

gi.require_version("Atk", "1.0")
from gi.repository import Atk  # noqa: E402


class Collecting(Windows):
    def setUp(self):
        super().setUp()
        os.environ["GH_TOKEN"] = "invented"

    def add(self, *names, **values):
        for name in names:
            self.fake.add(name, views={self.fake.day(1): (30, 9)}, stars={self.fake.day(40): 7}, **values)

    def invented(self, number, days=365):
        """A history that was collected yesterday, of repositories that GitHub knows."""
        self.history(number, days)
        store = open_history()
        for row in store.repositories():
            self.add(row["name"], id=row["github_id"])
        with store.writing():
            store.connection.execute("UPDATE runs SET started = ?, finished = ?", (self.fake.ago(hours=5),) * 2)
        store.close()

    def shown(self, window):
        bar = window.progress.bar
        return bar.get_fraction() if bar.get_visible() and not window.progress.pulsing else None

    def long_work(self, then=lambda: None):
        """A work that lasts as long as the test needs, and what ends it."""
        end = threading.Event()
        self.addCleanup(end.set)
        return lambda *_: (end.wait(20), then())[1], end.set

    def hold(self):
        """GitHub answers nothing any more until follow() is called."""
        self.fake.held = lambda _name: True

    def follow(self, window, stop_at="", text=None):
        """What the bar and its sentence show until the end of a collection: [(share or None, text)].

        Or until GitHub is asked for ``stop_at``, which waits for the next call, when the window shows ``text``.
        """
        found = []
        self.fake.held = lambda name: bool(stop_at) and stop_at in name

        def ended():
            now = self.shown(window), window.updated.get_text()
            if window.following and now not in found[-1:]:
                found.append(now)
                self.assertEqual(window.progress.bar.get_accessible().get_name(), now[1])
            return not window.following or (text and text in now[1])

        wait(ended, 40)
        self.assertEqual(window.following, bool(text))
        return found

    def drawn(self, bar):
        """The colours of its two ends."""
        settle()
        width, found = bar.get_allocated_width(), pixels(bar)
        return [[part / 255 for part in found[bar.get_allocated_height() // 2 * width + x]] for x in (2, width - 3)]

    def check(self, found):
        """It pulses first, then only grows, to its end."""
        shares = [share for share, _ in found]
        known = [share for share in shares if share is not None]
        self.assertEqual(shares[: len(shares) - len(known)], [None] * (len(shares) - len(known)))
        self.assertEqual(known, sorted(known))
        self.assertEqual(found[0][1], "Looking at GitHub…")
        return known


class Bar(Collecting):
    def test_first_collection(self):
        """It is said that the past takes longer, and the figures of a repository do not wait for the others."""
        self.settings["ready"] = False
        issues = [issue("alice", self.fake.ago(days=n), name="octo/anvil") for n in range(450)]
        self.add("octo/anvil", issues=issues, created="2024-01-01")
        self.add("octo/clock", "octo/lamp")
        window = self.open(900, 600)
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        self.hold()
        page.start.clicked()
        found = self.follow(window, "clock/traffic/views", "Reading the figures, 2 of 3 repositories")
        self.assertEqual(window.message.get_text(), module.FIRST)
        views = {row[0].title: row[0].figures["views"].number for row in window.list.sorted}
        self.assertEqual((views["anvil"], views["clock"]), (30, None))
        self.picture(window, "progress-first-900")
        resize(window, 1100, 720)
        found += self.follow(window, "issues", "Reading the past, 2 of 3 repositories")
        for number in range(2, 5):  # the pages of its issues
            before = self.shown(window)
            self.fake.held = lambda name, number=number: name == "issues" and self.fake.requests.count(name) > number
            wait(lambda before=before: self.shown(window) > before)
            found.append((self.shown(window), window.updated.get_text()))
        self.picture(window, "progress-first-past-1100")
        ends, stop = [], window.progress.stop
        self.replace(window.progress, "stop", lambda complete=False: (ends.append(complete), stop(complete)))
        found += self.follow(window)
        self.check(found)
        self.assertEqual(ends[0], True, "the end is shown for a moment")
        wait(lambda: not window.progress.bar.get_visible(), 2)
        self.assertFalse(window.messages.get_visible())
        self.assertEqual(window.updated.get_text(), "Updated just now")
        self.assertTrue(window.refresh.get_sensitive())

    def test_nothing_moves_around_it(self):
        self.invented(4)
        for theme, size in (("light", (1100, 720)), ("dark", (900, 600))):
            with self.subTest(theme):
                self.settings["theme"] = theme
                window = self.open(*size)
                self.assertFalse(window.following)
                window.collect()
                self.follow(window)

                def places(window=window):
                    widgets = window.stack, window.list, window.panel.chart, window.refresh, window.attention
                    return [(p.x, p.y, p.width, p.height) for p in (w.get_allocation() for w in widgets)]

                settle()  # the end of the first collection is placed at the next image only
                before = places()
                line = window.panel.activity.get_child_at(0, 0)
                line.grab_focus()
                self.hold()
                window.refresh.clicked()
                self.assertEqual(self.shown(window), None)
                self.assertTrue(window.progress.bar.get_visible() and not window.refresh.get_sensitive())
                found = self.follow(window, "small-forge/traffic/clones", "3 of 4 repositories")
                self.assertEqual(places(), before)
                self.assertGreaterEqual(scale.contrast(*self.drawn(window.progress.bar)), scale.CONTRAST)
                self.picture(window, f"progress-{theme}-{size[0]}")
                self.assertTrue(line.is_focus(), "the keyboard stays where it was")
                found += self.follow(window)
                self.check(found)
                self.assertEqual(places(), before)
                window.destroy()

    def test_forty_repositories(self):
        self.invented(40, days=60)
        window = self.open()
        self.hold()
        window.collect()
        found = self.follow(window, f"{sorted(self.fake.repositories)[26]}/traffic/views", "39 of 40 repositories")
        self.picture(window, "progress-forty")
        self.check(found + self.follow(window))
        self.assertEqual(window.store.last_failures(), [])

    def test_a_pause(self):
        """GitHub limits what it does in a minute: the bar stops, and the window says why and for how long."""
        self.invented(3)
        window, spent = self.open(), [[time.monotonic() - 55.5, 79.9]]
        config.write(running.spent_file(), json.dumps({"spent": [spent, spent]}))
        self.replace(module, "SLOW", 2)  # less than the pause
        window.collect()
        wait(lambda: "limit for a minute" in window.updated.get_text())
        self.assertRegex(
            window.updated.get_tooltip_text(), "^Waiting [345] s: GitHub’s limit for a minute\nGitHub limits"
        )
        window._tell_progress({**window.told, "what": "figures", "total": 3})
        self.assertIn("minute\nReading the figures, 0 of 3 repositories\nGitHub", window.updated.get_tooltip_text())
        self.picture(window, "progress-pause")
        texts = [text for _, text in self.follow(window)]
        self.assertIn("Waiting 3 s: GitHub’s limit for a minute", texts)
        self.assertNotIn("Waiting for GitHub…", texts, "it answers")
        self.assertRegex(texts[-1], "^Reading the (figures|past), ")  # the window looks ten times a second only
        self.assertEqual(window.updated.get_text(), "Updated just now")


class Interrupted(Collecting):
    def test_killed(self):
        """By the system for example: the bar goes away, and it is said. Then another collection starts from zero."""
        self.invented(3)
        window = self.open()
        for started_here in (True, False):
            with self.subTest(started_here=started_here):
                command = [sys.executable, str(ROOT / "collector.py"), "--once", "--no-notification"]
                self.hold()
                if started_here:
                    window.collect()
                else:
                    other = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                wait(lambda: window.following)
                self.follow(window, "small-forge/traffic/clones", "2 of 3 repositories")
                killed_at = self.shown(window)
                self.assertGreater(killed_at, 0.6)
                if started_here:
                    window.collector.force_exit()
                else:
                    other.kill()
                    other.wait()
                wait(lambda: not window.following, 3)
                self.assertFalse(window.progress.bar.get_visible())
                self.assertTrue(window.refresh.get_sensitive())
                self.assertEqual(window.message.get_text(), "The last collection stopped. It was interrupted.")
                self.picture(window, f"progress-killed-{'here' if started_here else 'elsewhere'}")
        self.fake.delay = 0.1
        self.hold()
        find_button(window.messages, "Try again").clicked()
        found = self.follow(window)
        self.assertLess(self.check(found)[0], killed_at)
        self.assertFalse(window.messages.get_visible())

    def test_refused_in_the_middle(self):
        self.invented(3)
        window = self.open()
        self.hold()
        window.collect()
        self.follow(window, "small-forge/traffic/clones", "2 of 3 repositories")
        self.fake.limit_after = 0
        last = self.follow(window)[-1]
        self.assertTrue(0.6 < last[0] < 1, last)
        self.assertFalse(window.progress.bar.get_visible())
        self.assertIn("GitHub allows no more requests until", window.message.get_text())


class Elsewhere(Collecting):
    def test_preferences_show_it_too(self):
        """The daily collection, or one of another copy, is not started by this window."""
        self.invented(2)
        window = self.open()
        with running.collection():
            progress = running.Progress(self.fake.ago())
            progress.tell()
            window.show_preferences("Collection")
            preferences = window.preferences
            wait(lambda: preferences.doing.get_text() == "Looking at GitHub…")
            self.assertTrue(preferences.progress.pulsing and not preferences.collect.get_sensitive())
            progress.plan("figures", 2, 8)
            with progress.step(2):
                pass
            progress.written(window.repositories[0].id)
            wait(lambda: preferences.progress.bar.get_fraction() == 0.25)
            with progress.step(4):
                progress.answered()
                wait(lambda: preferences.progress.bar.get_fraction() == window.progress.bar.get_fraction() == 0.375)
                bar = preferences.progress.bar.get_accessible()
                text = "Reading the figures, 1 of 2 repositories"
                self.assertEqual((bar.get_role(), bar.get_name()), (Atk.Role.PROGRESS_BAR, text))
                self.assertEqual(bar.get_value_and_text()[0], 0.375)
                self.picture(preferences, "progress-preferences")
            with mock.patch.object(module, "SLOW", 0.2):
                wait(lambda: window.updated.get_text() == "Waiting for GitHub…")
            window.store.save_run(self.fake.ago(), self.fake.ago(), "octo", 2, 2, None, [])
        wait(lambda: not window.following)
        self.assertEqual((preferences.progress.bar.get_fraction(), preferences.doing.get_text()), (1, ""))
        wait(lambda: not preferences.progress.bar.get_visible(), 2)
        self.assertTrue(preferences.collect.get_sensitive())
        self.assertFalse(window.unrecorded)
        preferences.destroy()

    def test_a_collection_of_another_version(self):
        """Another copy of the program, or the one that was there before an update, may tell other things."""
        self.history(2, 30)
        window = self.open()
        with running.collection():
            told = {"started": self.fake.ago(), "share": 0.4, "name": "lantern", "position": 1, "total": 2}
            config.write(running.progress_file(), json.dumps(told))
            wait(lambda: window.progress.bar.get_fraction() == 0.4)
            self.assertEqual(window.updated.get_text(), "Looking at GitHub…")
        wait(lambda: not window.following)
        self.assertEqual(len(window.repositories), 2)

    def test_forget_waits_for_the_end(self):  # I2
        """What the collection reads of a repository would come back, or have no place any more."""
        self.history(2, 30)
        window = self.open()
        window.show_preferences("Data")
        preferences, asked = window.preferences, []
        self.replace(preferences, "_agree", lambda title, *_: asked.append(title) or True)
        name = preferences.forgotten.get_active_text()
        days = f"SELECT count(*) FROM traffic JOIN repositories ON id = repository WHERE name = '{name}'"
        with running.collection():
            preferences.forget.clicked()
            self.assertEqual(self.said(), f"{name} was not forgotten\n{running.BUSY}")
            self.assertEqual(asked, [], "nothing is asked for nothing")
        with running.collection(), mock.patch.object(running, "is_running", lambda: False):  # it starts just after
            preferences.forget.clicked()
            self.assertEqual(self.said(), f"{name} was not forgotten\n{running.BUSY}")
        self.assertEqual(window.store.value(days), 30)
        preferences.forget.clicked()
        self.assertEqual((len(asked), window.store.value(days), len(window.repositories)), (2, 0, 1))
        preferences.destroy()

    def test_nothing_is_forgotten_without_the_question(self):  # S1
        """A collection may end between the moment when it is seen and the one when its place is taken."""
        self.history(2, 30)
        window = self.open()
        window.show_preferences("Data")
        preferences, asked = window.preferences, []
        self.replace(preferences, "_agree", lambda *_: asked.append(True))
        days = window.store.value("SELECT count(*) FROM traffic")
        with mock.patch.object(running, "is_running", lambda: True):
            GLib.idle_add(preferences._forget)
            self.assertIn(running.BUSY, self.said())
        self.assertEqual((window.store.value("SELECT count(*) FROM traffic"), asked), (days, []))
        preferences._forget()
        self.assertEqual((window.store.value("SELECT count(*) FROM traffic"), asked), (days, [True]))

    def test_what_is_added_meanwhile_is_read_too(self):
        """The collection that is running has already listed what it reads: another one follows it."""
        self.invented(2)
        self.add("guild/great-tool", permission="READ")
        self.fake.organisations = {"octo-guild": None}
        self.add("octo-guild/bell")
        window = self.open()
        for add, name in (
            (self.add_by_hand, "guild/great-tool"),
            (self.follow_the_guild, "octo-guild/bell"),
        ):
            with self.subTest(name):
                self.hold()
                window.collect()
                self.follow(window, "tide-clock/traffic/clones", "Reading the figures")
                window.show_preferences()
                add(window)
                find = lambda name=name: next((r for r in window.repositories if r.name == name), None)  # noqa: E731
                self.assertTrue(window.following)
                self.fake.held = lambda _name: False
                wait(lambda find=find: find() and find().series["stars"])
                wait(lambda: not window.following)
                settle()
                self.assertFalse(window.following, "one more is enough")
                window.preferences.destroy()

    def add_by_hand(self, window):
        other = every(window.preferences, OtherRepository)[0]
        other.entry.set_text("guild/great-tool")
        other.button.clicked()
        wait(other.button.get_sensitive)

    def follow_the_guild(self, window):
        wait(window.preferences.accounts.get_children)
        boxes = every(window.preferences.accounts, Gtk.CheckButton)
        next(check for check in boxes if "octo-guild" in check.get_label()).set_active(True)

    def test_import_and_export(self):
        self.history(2, 30)
        window = self.open()
        window.show_preferences("Data")
        preferences = window.preferences
        seen = []

        def fail():
            raise ValueError("invented")

        for name, start in (
            ("preview", lambda: preferences.import_file("/none")),
            ("export", lambda: preferences._with_history("Writing the file…", lambda s: exchange.export(s, ""), print)),
        ):
            slowly, end = self.long_work(fail)
            with mock.patch.object(exchange, name, slowly), mock.patch("builtins.print"):
                start()
                settle(0.1)
                seen.append(preferences.doing.get_text())
                self.assertTrue(preferences.progress.pulsing and preferences.progress.bar.get_visible())
                self.assertFalse(preferences.book.get_sensitive())
                self.picture(preferences, f"progress-{name}")
                end()
                wait(lambda: not preferences.working)
                self.assertFalse(preferences.progress.pulsing or preferences.progress.bar.get_visible())
                for dialog in dialogs():
                    if isinstance(dialog, Gtk.MessageDialog):
                        dialog.response(Gtk.ResponseType.CLOSE)
        self.assertEqual(seen, ["Reading the file…", "Writing the file…"])
        preferences.destroy()

    def test_pull(self):
        self.history(2, 30)
        folder = str(self.folder / "code")
        self.replace(clones, "find", lambda _folders: {f"octo/{invented.NAMES[0]}": [folder]})
        self.replace(clones, "state", lambda *_: clones.State("2 commits behind GitHub", can_pull=True))
        slowly, end = self.long_work()
        self.replace(clones, "pull", slowly)
        window = self.open()
        panel = window.panel
        window.list.select(window.repositories[0].id)
        wait(panel.pull.get_visible)
        panel.pull.clicked()
        window.reload()  # a collection goes on
        settle(0.1)
        self.assertEqual(panel.clone_text.get_text(), "Clone: bringing the new commits…")
        self.assertTrue(panel.spinner.get_visible() and not panel.pull.get_sensitive())
        self.picture(window, "progress-pull")
        end()
        wait(panel.pull.get_sensitive)
        wait(lambda: "behind" in panel.clone_text.get_text())
        self.assertFalse(panel.spinner.get_visible())

    def test_update(self):
        self.history(1, 30)
        slowly, end = self.long_work(lambda: update.Outcome("Up to date", ""))
        self.replace(update, "check", slowly)
        window = self.open()
        window.show_about()
        dialog = dialogs()[0]
        self.assertTrue(dialog.spinner.get_visible())
        self.assertFalse(any(action.get_visible() for action in dialog.actions.values()))
        end()
        wait(lambda: not dialog.spinner.get_visible())
        dialog.destroy()
