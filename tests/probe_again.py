"""What is found again at the next start: the size and the place of each window, and what was shown.

There is no window manager here: a window stays where it is put, and is never maximized. EachWindow can also be run with
a real one, whose name is in WM: see run_tests.sh.
"""

import contextlib
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from windows import APPLICATION, Windows, dialogs, every, find_button, resize, settle, setUpModule, wait  # noqa: F401

from gpm import about, config, places
from gpm import preferences as preferences_module
from gpm import window as module
from gpm.gtk import Gdk, Gtk
from gpm.listing import EVERYTHING
from gpm.opening import open_history

SCREEN = 1366, 900  # that of the tests


class NextStart(Windows):
    def again(self):
        """The program is closed, then started again."""
        APPLICATION.window.destroy()
        self.settings = config.load()
        return self.open(0)

    @staticmethod
    def about():
        return next(dialog for dialog in dialogs() if isinstance(dialog, about.AboutDialog))

    def all_windows(self, window):
        """Each one with the keyboard on the main window or on the first dialog, as a click in the menu would do.

        Some desktops move a dialog that opens over another one that has the keyboard: so “About” is before the help.
        """
        window.show_preferences()
        window.show_about()
        window.show_help()
        settle()
        windows = {"": window, "preferences": window.preferences, "help": window.help, "about": self.about()}
        wait(lambda: all(one.place.first for one in windows.values()))  # where the desktop has put them
        return windows


class Stopped(Windows):
    PROGRAM = """
import os, runpy, signal, sys
signal.signal(signal.SIGINT, signal.default_int_handler)  # why: see test_stopped_in_a_terminal
sys.argv.pop(0)
sys.path.insert(0, os.path.dirname(sys.argv[0]))
from gpm.gtk import GLib, Gtk

def stop():
    shown = any(window.get_mapped() for window in Gtk.Window.list_toplevels())
    if shown:
        os.kill(os.getpid(), signal.SIGINT)
    return not shown

GLib.timeout_add(20, stop)
runpy.run_path(sys.argv[0], run_name="__main__")
"""

    def test_in_the_terminal_where_it_was_started(self):
        """Ctrl+C leaves no page of errors there."""
        self.history(3, 30)
        config.save(self.settings)
        alone = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.folder}/no-bus"}  # not that of the tests
        command = [sys.executable, "-c", self.PROGRAM, str(config.PROGRAM / "github_project_monitor.py")]
        done = subprocess.run(command, env=alone, stderr=subprocess.PIPE, text=True, timeout=40)
        self.assertEqual((done.returncode, "Traceback" in done.stderr), (130, False), done.stderr)


class EachWindow(NextStart):
    def test_its_size_and_its_place(self):
        self.history(3, 60)
        window = self.open(0)
        wanted = {
            "": (60, 40, 1000, 650), "preferences": (150, 80, 820, 600), "help": (400, 120, 700, 560),
            "about": (500, 200),
        }  # fmt: skip
        windows = self.all_windows(window)
        for name, (x, y, *size) in wanted.items():
            windows[name].move(x, y)
            if size:
                resize(windows[name], *size)
        keys = "x", "y", "width", "height"
        expected = {f"{name} {key}".strip(): value for name, place in wanted.items() for key, value in zip(keys, place)}
        wait(lambda: config.load()["layout"] == expected)  # the session may end while they are open

        for _ in range(3):  # and they do not move a little each time
            for name, one in self.all_windows(self.again()).items():
                x, y, *size = wanted[name]
                wait(lambda one=one, place=(x, y): tuple(one.get_position()) == place)
                self.assertEqual(list(one.get_size())[: len(size)], size, name)
        APPLICATION.window.destroy()
        self.assertEqual(config.load()["layout"], expected)
        self.assertEqual(dialogs(), [], "they are closed with it")

    @unittest.skipUnless(os.environ.get("WM"), "nothing maximizes a window without a window manager")
    def test_maximized(self):
        self.history(3, 60)
        window = self.open(1000, 650)
        window.move(150, 100)
        kept = {"x": 150, "y": 100, "width": 1000, "height": 650}
        wait(lambda: config.load()["layout"] == kept)
        window.maximize()
        wait(lambda: config.load()["layout"] == {**kept, "maximized": 1})
        for _ in range(2):
            window = self.again()
            wait(window.is_maximized)
        window.unmaximize()
        wait(lambda: not window.is_maximized() and tuple(window.get_size()) == (1000, 650))
        wait(lambda: "maximized" not in config.load()["layout"])
        x, y = window.get_position()
        self.assertTrue(abs(x - 150) <= 10 and abs(y - 100) <= 10, (x, y))  # Xfce forgets the width of its borders


class Places(NextStart):
    def test_closed_at_once(self):
        """Before the time of writing it."""
        self.replace(places, "SOON", 60_000)
        self.history(2, 30)
        window = self.open(1000, 650)
        window.move(33, 44)
        settle()
        window = self.again()
        self.assertEqual((*window.get_position(), *window.get_size()), (33, 44, 1000, 650))

    def test_nobody_moved_them(self):
        """The desktop then places the dialogs, over the window, wherever it is. The main window has none to follow."""
        self.history(2, 30)
        window = self.open(0)
        self.all_windows(window)
        settle(0.5)
        window.destroy()
        self.assertEqual(set(config.load()["layout"]), {"x", "y"})

    def test_a_screen_that_is_not_there(self):
        """What cannot be taken with the mouse is placed by the desktop; the rest stays, also over the edge."""
        self.history(2, 30)
        size = {"width": 800, "height": 600}
        for place, kept in {
            (5000, 40): False, (-790, 40): False, (40, -90): False, (40, 890): False, (1300, 40): False,
            (-600, 500): True, (1200, 860): True, (0, 0): True,
        }.items():  # fmt: skip
            self.settings["layout"] = {"x": place[0], "y": place[1], **size}
            window = self.open(0)
            x, y = window.get_position()
            self.assertEqual((x, y) == place, kept, place)
            self.assertTrue(-700 <= x <= SCREEN[0] - 100 and 0 <= y <= SCREEN[1] - 30, (place, x, y))
            window.destroy()
            self.assertEqual([config.load()["layout"][key] for key in "xy"], [x, y])
        self.settings["layout"] = {"x": 200, "y": -5, **size}  # as Xfce gives it back once it is not maximized
        self.assertEqual(tuple(self.open(0).get_position()), (200, 0))

    def test_written_by_hand(self):
        self.history(2, 30)
        for wrong in (
            {"x": 50}, {"y": 50}, {"x": "50", "y": 50}, {"x": 10**30, "y": 50}, {"x": 5.5, "y": 50},
            {"width": 10**12, "height": 700}, {"width": 90_000, "height": 90_000}, {"width": -4, "height": 0},
            {"list": -10**9, "lists": 10**9}, {"attention": 7, "unfolded": -1, "maximized": 0},
        ):  # fmt: skip
            self.settings["layout"] = wrong
            window = self.open(0)
            x, y, width, height = *window.get_position(), *window.get_size()
            self.assertTrue(0 <= x < SCREEN[0] and 0 <= y < SCREEN[1], wrong)
            self.assertTrue(400 <= width <= SCREEN[0] and 300 <= height <= SCREEN[1], wrong)
            window.destroy()

    def test_wayland(self):
        """It does not tell the place of a window, and does not let it be chosen."""
        self.history(2, 30)
        for owner in (places, preferences_module):
            self.replace(owner, "can_be_placed", lambda: False)
        self.settings["layout"] = {"x": 70, "y": 60, "width": 1000, "height": 650}
        window = self.open(0)
        self.assertNotEqual(tuple(window.get_position()), (70, 60))
        resize(window, 1010, 660)
        window.move(90, 90)
        window.show_preferences("Appearance")
        texts = [one.get_text() for one in every(window.preferences.book, Gtk.Label)]
        self.assertTrue(any("Wayland" in text for text in texts))
        window.preferences.move(10, 10)
        settle()
        window.destroy()
        kept = {"x": 70, "y": 60, "width": 1010, "height": 660}  # the place is that of another desktop, for its return
        self.assertEqual(config.load()["layout"], kept)

    def test_the_whole_screen(self):
        """The place that it had before is kept, whatever the desktop says first."""
        self.replace(places, "SOON", 60_000)  # it is closed before
        self.history(2, 30)
        window = self.open(1000, 650)
        window.move(30, 40)
        settle()
        window = self.again()
        window.move(0, 0)
        resize(window, *SCREEN)  # some make it larger…
        self.replace(window, "is_maximized", lambda: True)
        window.emit("window-state-event", Gdk.Event.new(Gdk.EventType.WINDOW_STATE))  # … then say why
        settle()
        asked = []
        self.replace(module.Window, "maximize", lambda window: asked.append(window))  # nothing does it here
        for _ in range(2):  # it is then put back, as if by hand
            window = self.again()
            self.assertEqual((*window.get_position(), *window.get_size()), (30, 40, 1000, 650))
            self.assertEqual(len(asked), 1)
            settle()

    def test_the_height_of_a_title_bar(self):
        """GNOME takes it from a window that was maximized at the start, once it is not any more."""
        self.history(2, 30)
        whole = [True]
        self.replace(module.Window, "maximize", lambda _window: None)
        self.replace(module.Window, "is_maximized", lambda _window: whole[0])
        kept = {"x": 30, "y": 40, "width": 1000, "height": 650}
        self.settings["layout"] = {**kept, "maximized": 1}
        window = self.open(0)
        wait(lambda: not window.place.now)
        whole[0] = False
        window.resize(1000, 611)
        wait(lambda: config.load()["layout"] == kept and tuple(window.get_size()) == (1000, 650))
        settle(0.5)
        resize(window, 1000, 611)  # this time, it was chosen
        settle(0.5)
        self.assertEqual((tuple(window.get_size()), config.load()["layout"]["height"]), ((1000, 611), 611))

    def test_without_any_border(self):
        """The desktop can also show it alone on the screen: this is for a moment."""
        self.history(2, 30)
        window = self.open(1000, 650)
        window.move(30, 40)
        settle(0.5)
        surface = SimpleNamespace(get_state=lambda: Gdk.WindowState.FULLSCREEN)
        self.replace(window, "get_window", lambda: surface)
        window.move(0, 0)
        resize(window, *SCREEN)
        settle(0.5)
        window = self.again()
        self.assertEqual((*window.get_position(), *window.get_size()), (30, 40, 1000, 650))

    def test_another_screen(self):
        """Maximized there, it comes back there."""
        self.history(2, 30)
        areas = []
        for left in (0, SCREEN[0]):
            area = Gdk.Rectangle()
            area.x, area.y, area.width, area.height = left, 20, SCREEN[0], SCREEN[1] - 20
            areas.append(area)
        self.replace(places, "screen", lambda x=0, y=0: areas[x >= SCREEN[0]])
        window = self.open(1000, 650)
        window.move(30, 40)
        settle(0.5)
        self.replace(window, "is_maximized", lambda: True)
        window.move(SCREEN[0], 20)
        resize(window, *SCREEN)
        window.destroy()
        kept = {"x": SCREEN[0], "y": 20, "width": 1000, "height": 650, "maximized": 1}
        self.assertEqual(config.load()["layout"], kept)


class Shown(NextStart):
    def test_in_the_window(self):
        self.history(9, 60)
        window = self.open()
        rows = len(window.list.sorted)
        window.attention.toggle.clicked()
        window.attention.grid.get_child_at(2, 2).clicked()  # it unfolds
        attention = window.attention.complete, window.attention.unfolded
        window.search.set_text("night")  # it is not kept: it would hide the others for no reason that is seen
        window.search.emit("activate")  # the Enter key
        chosen = window.selected
        self.assertNotEqual(chosen, EVERYTHING)
        window.periods["365"].set_active(True)
        window.panel.tiles["stars"].set_active(True)
        window.panel.units.set_active_id("month")
        window.list.numbers.get_column(1).clicked()

        def state(window):
            panel = window.panel
            shown = panel.metric, panel.unit, panel.units.get_active_id(), panel.tiles["stars"].get_active()
            return window.selected, window.list.current(), shown, window.settings["period"], window.settings["sort"]

        before = state(window)
        self.assertEqual(before[2], ("stars", "month", "month", True))
        wait(lambda: config.load()["last"].get("unit") == "month")  # the session may end
        window = self.again()
        self.assertEqual(state(window), before)
        self.assertEqual((window.attention.complete, window.attention.unfolded), attention)
        self.assertEqual((window.search.get_text(), len(window.list.sorted)), ("", rows))
        wait(lambda: not window.saving)  # what the start has changed: nothing else than what follows is then written
        window.periods["all"].set_active(True)  # the days are then grouped in another way
        wait(lambda: "unit" not in config.load()["last"])
        wait(lambda: not window.saving)
        window.list.select(EVERYTHING)
        wait(lambda: "repository" not in config.load()["last"])
        self.assertEqual(self.again().selected, EVERYTHING)

    def test_the_repository_changes(self):
        """Its name; then it is not followed any more, or is not there."""
        self.history(5, 60)
        window = self.open()
        chosen = window.repositories[3]
        window.list.select(chosen.id)
        window.destroy()
        self.assertEqual(config.load()["last"]["repository"], chosen.name)
        with contextlib.closing(open_history()) as store, store.writing():
            facts = {key: chosen.row[key] for key in ("github_id", "node_id", "private", "fork", "archived", "gone")}
            store.save_repository({**facts, "name": "octo/another-name"})
        window = self.again()
        self.assertEqual((window.selected, window.panel.repositories[0].name), (chosen.id, "octo/another-name"))
        window.destroy()
        self.assertEqual(config.load()["last"]["repository"], "octo/another-name")
        with mock.patch.object(module, "open_history", side_effect=OSError("No such disk")):
            self.again().destroy()  # nothing is shown for a while
        self.assertEqual(config.load()["last"]["repository"], "octo/another-name")
        with contextlib.closing(open_history()) as store:
            store.choose(chosen.id, False)
        self.assertEqual(self.again().selected, EVERYTHING)

    def test_a_long_list(self):
        """What was chosen is seen, without looking for it."""
        self.history(60, 30)
        window = self.open(1100, 720)
        last = window.list.sorted[len(window.list.sorted) - 1][0].number
        window.list.select(last)
        names = self.again().list.names
        settle()
        first, end = names.get_visible_range()
        chosen = names.get_selection().get_selected_rows()[1][0]
        self.assertTrue(first <= chosen <= end, (first, chosen, end))
        self.assertGreater(first.get_indices()[0], 0)

    def test_written_by_hand(self):
        self.history(3, 30)
        self.settings["last"] = {"repository": "nobody/nothing", "figure": "fame", "unit": "century", "tab": "None"}
        window = self.open()
        shown = window.selected, window.panel.metric, window.panel.units.get_active_id()
        self.assertEqual(shown, (EVERYTHING, "views", "day"))
        window.show_preferences()
        self.assertEqual(window.preferences.book.get_current_page(), 0)
        window.destroy()
        self.settings["last"] = {"repository": 3, "figure": None, "unit": ["day"], "tab": 1, "exports": "x"}
        window = self.open()
        self.assertEqual((window.selected, window.panel.metric), (EVERYTHING, "views"))
        window.show_preferences()

    def test_nothing_to_write(self):
        """The file is not written for nothing, and a folder that cannot be written is not worth a message."""
        self.history(3, 30)
        window = self.open(0)
        settle(0.6)
        window = self.again()
        settle(0.6)
        written = []
        save = config.save
        self.replace(config, "save", lambda settings: (written.append(1), save(settings)))
        window.reload()
        window.list.select(window.selected)
        settle(0.6)
        window.destroy()
        self.assertEqual(written, [])

        def refused(_settings):
            written.append(1)
            raise OSError("Read-only file system")

        window = self.open(0)
        written.clear()
        self.replace(config, "save", refused)
        window.list.select(window.repositories[1].id)
        wait(lambda: written)
        window.destroy()
        self.assertEqual(dialogs(), [])

    def test_the_tab_of_the_preferences(self):
        self.history(2, 30)
        window = self.open()

        def shown(window, *asked):
            window.show_preferences(*asked)
            book = window.preferences.book
            title = book.get_tab_label_text(book.get_nth_page(book.get_current_page()))
            window.preferences.destroy()
            return title

        self.assertEqual(shown(window), "Account")
        self.assertEqual(shown(window, "Local clones"), "Local clones")
        self.assertEqual(shown(window), "Local clones")
        self.assertEqual(shown(window, "Tools"), "Tools")
        self.assertEqual(shown(self.again()), "Tools")

    def test_the_folders(self):
        """An export goes where the last one went; a clone is looked for beside the last one."""
        self.history(2, 30)
        window, asked, answers = self.open(), [], []
        window.show_preferences("Data")
        preferences = window.preferences

        class Chooser:
            def __init__(self, title):
                self.title = title

            def set_current_folder(self, folder):
                asked.append((self.title, folder))

            def set_current_name(self, _name):
                pass

            def set_do_overwrite_confirmation(self, _yes):
                pass

            def run(self):
                return Gtk.ResponseType.ACCEPT if answers[0] else Gtk.ResponseType.CANCEL

            def get_filename(self):
                return str(answers[0])

        self.replace(Gtk.FileChooserNative, "new", lambda title, *_: Chooser(title))
        home, exports, work = str(Path.home()), self.folder / "exports", self.folder / "work"
        exports.mkdir()
        (work / "one").mkdir(parents=True)

        def answer(path, action):
            answers[:] = [path]
            action()

        answer(None, preferences._export)
        answer(exports / "one.zip", preferences._export)
        wait(lambda: not preferences.working and any(isinstance(one, Gtk.MessageDialog) for one in dialogs()))
        self.said()
        answer(None, preferences._import)
        answer(work / "one", preferences._add_folder)
        answer(None, preferences._add_folder)
        self.assertEqual([folder for _, folder in asked], [home, home, str(exports), home, str(work)])
        self.assertEqual({key: config.load()["last"][key] for key in ("exports", "clones")}, {
            "exports": str(exports), "clones": str(work),
        })  # fmt: skip
        (exports / "one.zip").unlink()
        exports.rmdir()
        answer(None, preferences._import)  # it is not there any more
        self.assertEqual(asked[-1][1], home)


if __name__ == "__main__":
    unittest.main()
