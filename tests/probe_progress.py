"""What the window shows while something is going on, whoever started it. Needs a display: see run_tests.sh."""

import os
import subprocess
import sys
import time
from unittest import mock

import cairo
import gi
import invented
from fake_github import issue
from helpers import ROOT
from windows import Windows, dialogs, find_button, settle, setUpModule, wait  # noqa: F401

from gpm import clones, exchange, running, scale, update
from gpm import window as module
from gpm.gtk import Gtk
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
        width, height = bar.get_allocated_width(), bar.get_allocated_height()
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
        bar.draw(cairo.Context(surface))
        surface.flush()
        points = [height // 2 * surface.get_stride() + 4 * x for x in (2, width - 3)]
        return [[part / 255 for part in reversed(bytes(surface.get_data()[n : n + 3]))] for n in points]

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
        page.start.clicked()
        found = self.follow(window, "clock/traffic/views", "Reading clock, 2 of 3")
        self.assertEqual(window.message.get_text(), module.FIRST)
        views = {row[0].title: row[0].figures["views"].number for row in window.list.sorted}
        self.assertEqual((views["anvil"], views["clock"]), (30, None))
        self.picture(window, "progress-first-900")
        window.resize(1100, 720)
        found += self.follow(window, "issues", "Reading the past of anvil, 1 of 3")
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

                before = places()
                line = window.panel.activity.get_child_at(0, 0)
                line.grab_focus()
                window.refresh.clicked()
                self.assertEqual(self.shown(window), None)
                self.assertTrue(window.progress.bar.get_visible() and not window.refresh.get_sensitive())
                found = self.follow(window, "small-forge/traffic/clones", "3 of 4")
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
        window.collect()
        found = self.follow(window, f"{sorted(self.fake.repositories)[26]}/traffic/views", "27 of 40")
        self.picture(window, "progress-forty")
        self.check(found + self.follow(window))
        self.assertEqual(window.last_failures(), [])


class Interrupted(Collecting):
    def test_killed(self):
        """By the system for example: the bar goes away, and it is said. Then another collection starts from zero."""
        self.invented(3)
        window = self.open()
        for started_here in (True, False):
            with self.subTest(started_here=started_here):
                command = [sys.executable, str(ROOT / "collector.py"), "--once", "--no-notification"]
                if started_here:
                    window.collect()
                else:
                    other = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.fake.held = lambda name: "small-forge/traffic/clones" in name
                wait(lambda: window.following)
                self.follow(window, "small-forge/traffic/clones", "2 of 3")
                killed_at = self.shown(window)
                self.assertGreater(killed_at, 0.32)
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
        find_button(window.messages, "Try again").clicked()
        found = self.follow(window, "paper-lantern/traffic/clones", "1 of 3")
        self.assertLess(self.check(found + self.follow(window))[0], killed_at)
        self.assertFalse(window.messages.get_visible())

    def test_refused_in_the_middle(self):
        self.invented(3)
        window = self.open()
        window.collect()
        self.follow(window, "small-forge/traffic/clones", "2 of 3")
        self.fake.limit_after = 0
        last = self.follow(window)[-1]
        self.assertTrue(0.3 < last[0] < 0.7, last)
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
            progress.plan(8)
            progress.begin(2)
            progress.begin(4, 4, name="tool", position=1, total=2)
            wait(lambda: preferences.progress.bar.get_fraction() == 0.25)
            progress.answered()
            wait(lambda: preferences.progress.bar.get_fraction() == window.progress.bar.get_fraction() == 0.375)
            bar = preferences.progress.bar.get_accessible()
            self.assertEqual((bar.get_role(), bar.get_name()), (Atk.Role.PROGRESS_BAR, "Reading tool, 1 of 2"))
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

    def test_import_and_export(self):
        self.history(2, 30)
        window = self.open()
        window.show_preferences("Data")
        preferences = window.preferences
        seen = []

        def slowly(*_):
            time.sleep(0.3)
            raise ValueError("invented")

        for name, start in (
            ("preview", lambda: preferences.import_file("/none")),
            ("export", lambda: preferences._with_history("Writing the file…", lambda s: exchange.export(s, ""), print)),
        ):
            with mock.patch.object(exchange, name, slowly), mock.patch("builtins.print"):
                start()
                settle(0.1)
                seen.append(preferences.doing.get_text())
                self.assertTrue(preferences.progress.pulsing and preferences.progress.bar.get_visible())
                self.assertFalse(preferences.book.get_sensitive())
                self.picture(preferences, f"progress-{name}")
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
        self.replace(clones, "pull", lambda _folder: time.sleep(0.5))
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
        wait(panel.pull.get_sensitive)
        wait(lambda: "behind" in panel.clone_text.get_text())
        self.assertFalse(panel.spinner.get_visible())

    def test_update(self):
        self.history(1, 30)
        self.replace(update, "check", lambda: time.sleep(0.3) or update.Outcome("Up to date", ""))
        window = self.open()
        window.show_about()
        dialog = dialogs()[0]
        self.assertTrue(dialog.spinner.get_visible())
        self.assertFalse(any(action.get_visible() for action in dialog.actions.values()))
        wait(lambda: not dialog.spinner.get_visible())
        dialog.destroy()
