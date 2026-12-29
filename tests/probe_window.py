"""The real window, with an invented GitHub. Needs a display and dbus-run-session: see run_tests.sh.

PICTURES=folder keeps a picture of what each test shows.
"""

import contextlib
import dataclasses
import gc
import importlib
import io
import itertools
import os
import re
import shutil
import sqlite3
import threading
import time
import unittest
import weakref
import zipfile
from datetime import datetime, timedelta
from unittest import mock

import cairo
from fake_github import NO_RIGHT, release
from helpers import BUS, ROOT
from windows import (  # noqa: F401
    APPLICATION,
    Windows,
    dialogs,
    every,
    find_button,
    resize,
    scroll,
    settle,
    setUpModule,
    wait,
    wheel,
)

from gpm import (
    NAME,
    PAGE,
    VERSION,
    about,
    choices,
    clones,
    config,
    exchange,
    figures,
    first_run,
    launch,
    markdown,
    notify,
    opening,
    running,
    schedule,
    signin,
    update,
    words,
)
from gpm import chart as module_chart
from gpm import gtk as module_gtk
from gpm import preferences as preferences_module
from gpm import window as module
from gpm.gtk import Gdk, Gio, GLib, Gtk
from gpm.listing import EVERYTHING, LONGEST
from gpm.opening import open_history
from gpm.preferences import Preferences
from gpm.store import stamp, utc_now

SERVICE = "org.freedesktop.Notifications"


class FirstStart(Windows):
    def test_twelve_repositories(self):
        """Their list takes the room that is free, but hides none of the three steps."""
        self.settings["ready"] = False
        os.environ["GH_TOKEN"] = "invented"
        for number in range(12):
            self.fake.add(f"octo/tool-{number}")
        window = self.open(1100, 880)
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        settle()
        bar = page.choice.get_vadjustment()
        self.assertEqual(len(page.choice.model), 12)
        for height in (880, 720):
            resize(window, 1100, height)
            below = page.start.translate_coordinates(page.daily_note, 0, 0)[1] - page.daily_note.get_allocated_height()
            self.assertGreater(below, 0, "the last step is above the button")
            free = below > 60  # pixels: more than the margins
            self.assertFalse(free and bar.get_upper() > bar.get_page_size(), "a bar beside an empty space")
            self.picture(window, f"first-7-twelve-{height}")
        self.assertGreater(bar.get_upper(), bar.get_page_size(), "it could not be whole there")

    def test_from_nothing_to_the_figures(self):
        self.settings["ready"] = False
        yesterday = {self.fake.day(1): (30, 9), self.fake.day(2): (12, 5)}
        self.fake.add(
            "octo/tool", views=yesterday, stars={self.fake.day(40): 7}, releases=[release("v1", "2026-01-05", 3)]
        )
        self.fake.add("octo/secret", private=True)
        self.fake.add("octo/copy", fork=True)
        self.fake.add("octo/second")
        window = self.open()
        page = window.stack.get_visible_child()
        self.assertIsInstance(page, first_run.FirstRun)
        wait(lambda: "not signed in" in page.sign_in.state.get_text())
        self.assertTrue(page.sign_in.ways.get_visible())
        self.assertFalse(page.start.get_sensitive() or window.tools.get_visible())
        self.picture(window, "first-1-not-signed-in")

        os.environ["FAKE_GH"] = "invented"
        page.sign_in.token.grab_focus()
        page.sign_in.again.clicked()
        wait(lambda: "Signed in as octo" in page.sign_in.state.get_text())
        settle()
        self.assertTrue(window.get_focus().is_ancestor(page), "what had the keyboard is hidden: another one has it")
        ticked = {row[2]: row[1] for row in page.choice.model}
        self.assertEqual(ticked, {"tool": True, "secret": False, "copy": False, "second": True})
        page.choice._toggled(next(row for row in page.choice.model if row[2] == "second"))
        self.assertTrue(page.start.get_sensitive())
        self.picture(window, "first-2-signed-in")

        wait(lambda: "systemd" in page.daily_note.get_text())
        self.fake.delay = 0.05
        page.start.clicked()
        self.assertEqual(schedule.state().time, schedule.DEFAULT_TIME)
        wait(window.messages.get_visible)
        settle(0.05)
        self.assertEqual(window.message.get_text(), module.FIRST)
        below = window.messages.translate_coordinates(window.progress, 0, 0)[1] - window.progress.get_allocated_height()
        self.assertGreater(below, 3, "the bar and the message have the same colour: they would be one")
        self.picture(window, "first-3-collection")
        wait(lambda: window.repositories)
        said = window.attention.title.get_text(), window.panel.activity.get_child_at(0, 0).get_text()
        self.assertEqual(said, ("What needs your attention is not known yet", "Not known yet"))
        wait(lambda: window.repositories[0].series["views"] and not window.following)
        said = window.attention.title.get_text(), window.panel.activity.get_child_at(0, 0).get_text()
        self.assertEqual(said, ("Nothing needs your attention", "Nothing yet from other people"))
        self.assertEqual([r.name for r in window.repositories], ["octo/tool"])
        self.assertIn("42", window.panel.tiles["views"].value.get_text())
        self.assertIn("7", window.panel.tiles["stars"].value.get_text())
        self.picture(window, "first-3-figures")
        self.assertTrue(config.load()["ready"])

    def test_signed_in_from_a_terminal(self):
        """What GitHub CLI has written is looked at when the user comes back, and only then: this can ask for the
        password of the keyring, each time."""
        self.settings["ready"] = False
        self.fake.add("octo/tool")
        window = self.open()
        page = window.stack.get_visible_child()
        window.show_preferences("Account")
        boxes = page.sign_in, window.preferences.sign_in
        for box in boxes:
            wait(lambda box=box: "not signed in" in box.state.get_text())
        looks, look = [], choices.look_at_account
        self.replace(choices, "look_at_account", lambda settings: looks.append(settings) or look(settings))

        def come_back():
            for one in filter(None, (window, window.preferences)):
                one.notify("is-active")
            settle()
            return len(looks)

        self.assertEqual(come_back(), 0, "nothing has changed")
        os.environ["FAKE_GH"] = "invented"
        written = self.folder / "config" / "gh" / "hosts.yml"
        written.parent.mkdir()
        written.write_text("github.com:\n")
        self.assertEqual(come_back(), 2)
        for box in boxes:
            wait(lambda box=box: "Signed in as octo" in box.state.get_text())
            self.assertFalse(box.ways.get_visible())
        self.assertEqual(come_back(), 2)
        window.preferences.destroy()  # the page looks again after them
        page.start.clicked()
        wait(lambda: window.repositories and not window.following)
        written.unlink()  # “gh auth logout”: neither of them is there any more
        self.assertEqual(come_back(), 3)

    def test_with_the_preferences(self):
        """The page tells what was chosen there meanwhile, then begins with it."""
        self.settings["ready"] = False
        self.fake.add("octo/tool")
        self.fake.add("octo/secret", private=True)
        self.fake.organisations = {"octo-guild": None}
        self.fake.add("octo-guild/shared")
        window = self.open()
        page = window.stack.get_visible_child()
        wait(lambda: "not signed in" in page.sign_in.state.get_text())
        wait(lambda: f"at {schedule.DEFAULT_TIME}" in page.daily_note.get_text())
        window.show_preferences("Account")
        preferences = window.preferences
        self.assertTrue(preferences.get_modal(), "both could change the same things")
        os.environ["FAKE_GH"] = "invented"
        preferences.sign_in.again.clicked()
        wait(preferences.accounts.get_children)
        for text in ("Private repositories too", "Those of the organisation (octo-guild)"):
            find_button(preferences, text).set_active(True)
        wait(preferences.daily.get_sensitive)
        preferences.daily.set_active(True)
        wait(preferences.time.get_sensitive)
        preferences.hour.set_active_id("21")
        wait(lambda: "21:00" in preferences.mechanism.get_text())
        preferences.destroy()
        wait(lambda: "at 21:00" in page.daily_note.get_text() and len(page.choice.model) == 3)
        self.assertEqual([tuple(row)[1:3] for row in page.choice.model], [
            (True, "octo-guild/shared"), (True, "octo/secret"), (True, "octo/tool"),
        ])  # fmt: skip
        self.assertTrue(find_button(page, "Those of the organisation (octo-guild)").get_active())
        self.picture(window, "first-8-with-the-preferences")
        page.daily.set_active(False)  # this is said last
        page.start.clicked()
        wait(lambda: len(window.repositories) == 3 and not window.following)
        self.assertEqual(schedule.state().time, "")
        window.show_preferences()
        self.assertFalse(window.preferences.get_modal())
        window.preferences.destroy()

    def other_computer(self):
        """The history of two repositories, that are on GitHub too. This computer has none."""
        self.history(2, 40)
        for number, name in enumerate(("octo/paper-lantern", "octo/tide-clock")):
            self.fake.add(name, id=1000 + number, views={self.fake.day(1): (30, 9)})
        os.environ["GH_TOKEN"] = "invented"
        self.settings["ready"] = False
        return config.history_file().rename(self.folder / "other.sqlite3")

    def test_import_before_start(self):
        """The page stays there, since nothing is collected before “Start”, and tells what was imported."""
        former = self.other_computer()
        window = self.open()
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        window.show_preferences("Data")
        preferences = window.preferences
        self.replace(preferences, "_agree", lambda *_: True)
        preferences.import_file(str(former))
        said = self.said()
        self.assertIn("The history was imported", said)
        self.assertNotIn("Not followed", said, "this is chosen on the page, that is just behind")
        preferences.columns["downloads"].set_active(False)
        preferences.destroy()
        self.assertIs(window.stack.get_visible_child(), page)
        wait(lambda: page.sign_in.again.get_sensitive())
        self.assertEqual({row[2]: row[1] for row in page.choice.model}, {"paper-lantern": True, "tide-clock": True})
        page.start.clicked()
        wait(lambda: window.repositories and not window.following)
        self.assertGreater(len(window.repositories[0].series["views"]), 35)
        self.assertNotIn("downloads", window.list.columns)

    def test_history_replaced_before_start(self):
        """The empty one, that the window has just made, is not there any more."""
        former = self.other_computer()
        window = self.open()

        def pages():
            return [one for one in window.stack.get_children() if isinstance(one, first_run.FirstRun)]

        def remove():
            for file in config.data_folder().glob("history.sqlite3*"):
                file.unlink()

        [before] = pages()
        remove()
        window.reload()  # as after an import
        [page] = pages()
        self.assertIsNot(page, before)
        self.assertIs(window.stack.get_visible_child(), page)
        wait(page.start.get_sensitive)
        remove()
        former.replace(config.history_file())
        page.start.clicked()
        self.assertEqual(window.stack.get_visible_child_name(), "content")
        self.assertIsNone(window.stack.get_child_by_name("first run"))
        self.assertGreater(len(window.repositories[0].series["views"]), 35)
        wait(lambda: not window.following)

    def test_the_keyboard_is_never_lost(self):  # U8
        """What is not shown would take it too: the search there, then the list while no repository is followed."""
        self.settings["ready"] = False
        os.environ["GH_TOKEN"] = "invented"
        self.fake.organisations = {"octo-guild": None}
        self.fake.add("octo/tool")
        window = self.open()
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)

        def after(key, state=0):
            Gtk.accel_groups_activate(window, key, state)
            return window.get_focus()

        control = Gdk.ModifierType.CONTROL_MASK
        page.other.entry.grab_focus()
        self.assertIs(after(Gdk.KEY_f, control), page.other.entry)
        tick = find_button(page, "Those of the organisation (octo-guild)")
        for _ in range(2):  # then off again
            tick.grab_focus()
            tick.clicked()  # with the Space key
            wait(page.sign_in.again.get_sensitive)
            self.assertIs(window.get_focus(), tick, "GitHub was looked at, and it stays")
        page.choice._toggled(page.choice.model[0])
        self.fake.delay = 0.5
        page.start.grab_focus()
        page.start.clicked()
        wait(lambda: window.following)
        settle()
        self.assertIsNone(window.get_focus(), "the repositories are looked for: there is nothing to give it to")
        self.fake.delay = 0
        wait(lambda: not window.following)
        self.assertEqual(window.stack.get_visible_child_name(), "nothing")
        self.assertIs(window.get_focus(), window.choose)
        self.assertIs(after(Gdk.KEY_f, control), window.search)
        self.assertIs(after(Gdk.KEY_Escape), window.choose)
        window.search.grab_focus()
        window.choose.hide()  # as during a collection
        self.assertIs(after(Gdk.KEY_Escape), window.search, "there is no button at this moment")
        [tool] = [row["id"] for row in window.store.repositories()]
        for start, kept in ((window.choose, window.list.names), (window.search, window.search)):
            start.grab_focus()
            window.store.choose(tool, True)
            window.reload()
            self.assertEqual((window.stack.get_visible_child_name(), window.get_focus()), ("content", kept))
            window.list.names.grab_focus()
            window.store.choose(tool, False)
            window.reload()
            self.assertEqual((window.stack.get_visible_child_name(), window.get_focus()), ("nothing", window.choose))

    def test_without_a_repository_of_its_own(self):
        """An account whose repositories belong to an organisation, or that only follows those of others."""
        self.settings["ready"] = False
        os.environ["GH_TOKEN"] = "invented"
        self.fake.organisations = {"octo-guild": None}
        self.fake.add("octo-guild/shared", views={self.fake.day(1): (30, 9)})
        self.fake.add("someone/great-tool", permission="READ", stars={self.fake.day(3): 5})
        window = self.open()
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        self.assertEqual((len(page.choice.model), page.found.get_text()), (0, first_run.NOTHING_FOUND))
        self.picture(window, "first-4-no-repository")

        guild = next(c for c in every(page, Gtk.CheckButton) if "octo-guild" in (c.get_label() or ""))
        guild.set_active(True)
        wait(lambda: [row[2] for row in page.choice.model] == ["shared"])
        page.other.entry.set_text("https://github.com/someone/great-tool/issues/3")
        page.other.button.clicked()
        wait(lambda: len(page.choice.model) == 2)
        self.assertEqual(
            [tuple(row)[1:3] for row in page.choice.model], [(True, "octo-guild/shared"), (True, "someone/great-tool")]
        )
        self.picture(window, "first-5-organisation")

        window.show_preferences()  # Ctrl+comma works here too
        settle()
        window.preferences.destroy()
        window.collect()  # F5 waits for Start
        self.assertFalse(window.following)
        page.start.clicked()
        wait(lambda: len(window.repositories) == 2 and not window.following)

    def test_when_another_copy_already_collects_every_day(self):
        self.settings["ready"] = False
        os.environ["GH_TOKEN"] = "invented"
        other = self.folder / "other"
        other.mkdir()
        (other / "collector.py").touch()
        with mock.patch.object(config, "PROGRAM", other):
            schedule.enable("06:40")
        window = self.open()
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        already = "at 06:40. Another copy of the program already does it, in ~/other. You can change it"
        wait(lambda: already in page.daily_note.get_text())
        page.start.clicked()
        wait(lambda: not window.following)
        found = schedule.state()
        self.assertEqual((found.time, found.program), ("06:40", str(other / "collector.py")))

    def test_start_with_nothing(self):
        self.settings["ready"] = False
        os.environ["GH_TOKEN"] = "invented"
        window = self.open()
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        page.start.clicked()
        wait(lambda: window.following)
        wait(lambda: not window.following)
        self.assertEqual(window.stack.get_visible_child_name(), "nothing")
        find_button(window.stack, "Choose the repositories…").clicked()
        book = window.preferences.book
        self.assertEqual(book.get_tab_label_text(book.get_nth_page(book.get_current_page())), "Repositories")
        self.picture(window.preferences, "first-6-preferences")
        window.preferences.destroy()

    def test_token_without_keyring(self):
        self.settings["ready"] = False
        window = self.open()
        sign_in = window.stack.get_visible_child().sign_in
        wait(sign_in.again.get_sensitive)
        sign_in.token.set_text("ghp_invented")
        find_button(sign_in, "Sign in").clicked()
        self.assertIn("gh auth login", self.said())
        self.assertEqual(sign_in.token.get_text(), "")
        self.assertNotIn("ghp_invented", config.settings_file().read_text())

    def test_only_the_ways_that_would_be_used(self):  # K1
        """A variable is used before GitHub CLI, and GitHub CLI before a token that is pasted."""
        self.fake.failures = {".": (401, "Bad credentials")}
        self.settings["ready"] = False
        window = self.open()
        sign_in, kept = window.stack.get_visible_child().sign_in, []
        self.replace(signin, "from_keyring", lambda: kept and kept[-1])
        self.replace(signin, "keep_in_keyring", kept.append)

        def look(origin):
            sign_in.again.clicked()
            wait(lambda: f"GitHub refused the sign-in that comes from {origin}. " in sign_in.state.get_text())
            return sign_in.ways.get_mapped(), sign_in.token.get_mapped()

        wait(sign_in.again.get_sensitive)
        self.assertEqual((sign_in.ways.get_mapped(), sign_in.token.get_mapped()), (True, True))
        kept.append("ghp_old")
        self.assertEqual(look("the desktop keyring"), (True, True))
        os.environ["FAKE_GH"] = "invented"
        self.assertEqual(look("GitHub CLI"), (True, False))
        self.picture(window, "first-refused")
        os.environ["GH_TOKEN"] = "invented"
        self.assertEqual(look("the variable GH_TOKEN"), (False, False))
        self.assertNotIn("daily collection", sign_in.state.get_text())
        self.fake.failures = {}
        sign_in.again.clicked()
        wait(
            lambda: (
                "The daily collection does not see the variable GH_TOKEN: it uses GitHub CLI instead."
                in sign_in.state.get_text()
            )
        )
        self.picture(window, "first-variable")

        del os.environ["GH_TOKEN"], os.environ["FAKE_GH"]
        window.show_preferences("Account")
        preferences = window.preferences
        wait(preferences.forget_token.get_mapped)
        preferences.forget_token.clicked()
        wait(preferences.sign_in.token.get_mapped)  # another one can be pasted at once
        self.assertEqual(kept[-1], "")
        preferences.destroy()


class Figures(Windows):
    def test_periods_metrics_search_and_columns(self):
        self.history(5, 730)
        window = self.open()
        self.assertEqual(window.list.current(), EVERYTHING)
        chart = window.panel.chart
        for period, key in itertools.product(figures.PERIODS, figures.METRICS):
            window.periods[period].set_active(True)
            window.panel._choose(key)
            for unit in figures.units_of(key):
                window.panel.units.set_active_id(unit)
                settle(0)
                self.assertFalse(chart.drawing.empty)
        self.assertEqual(config.load()["period"], "all")
        self.picture(window, "main-all-by-year")
        window.search.set_text("TIDE")
        settle(0.3)
        self.assertEqual([row[0].title for row in window.list.sorted], ["tide-clock"])
        window.search.set_text("")
        settle(0.3)
        for column in (*window.list.names.get_columns(), *window.list.numbers.get_columns()):
            column.clicked()
            self.assertEqual(window.list.sorted[0][0].number, EVERYTHING)
            column.clicked()
            self.assertEqual(window.list.sorted[0][0].number, EVERYTHING)
        self.settings_of(window, columns=["clones"])
        self.assertEqual([column.get_title() for column in window.list.numbers.get_columns()], ["Clones"])

    def settings_of(self, window, **values):
        for key, value in values.items():
            window.settings[key] = value
            window.settings_changed(key)

    def test_keyboard_reads_the_chart(self):
        self.history(1, 60)
        window = self.open()
        chart = window.panel.chart
        chart.grab_focus()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.window, event.keyval = window.get_window(), Gdk.KEY_Left
        chart.event(event)
        self.assertIsNotNone(chart.pointed)
        view = window.list.numbers
        wait(lambda: sum(column.get_width() for column in view.get_columns()) <= view.get_allocated_width())
        self.picture(window, "main-pointed")

    def test_small_window_and_long_names(self):
        self.replace(launch, "editors", lambda: [])  # its button is then the longest
        self.history(40, 60, long_names=True)
        window = self.open(900, 600)
        self.assertLessEqual(window.get_preferred_width()[0], 900)
        window.list.select(2)
        settle()
        self.assertEqual(window.get_size(), (900, 600))
        for heading in window.panel.headings.values():  # Q10: it takes two lines rather than being cut
            self.assertIn("last\N{NO-BREAK SPACE}14\N{NO-BREAK SPACE}days", heading.get_text())
            self.assertFalse(heading.get_layout().is_ellipsized())
        self.picture(window, "main-long-names")

    def test_large_letters_cut_no_number(self):  # S3
        self.history(4, 400)
        self.settings["period"] = "365"
        desktop = Gtk.Settings.get_default()
        self.addCleanup(desktop.set_property, "gtk-xft-dpi", desktop.props.gtk_xft_dpi)
        for size, times, width in ((1, 1, 1100), (1.5, 1, 900), (1.5, 700, 900)):
            with contextlib.closing(open_history()) as store, store.writing():
                store.connection.execute("UPDATE traffic SET views = views * ?", (times,))
            desktop.props.gtk_xft_dpi = int(96 * 1024 * size)
            window = self.open(width, 600)
            self.assertEqual(window.get_size(), (width, 600))
            tiles = list(window.panel.tiles.values())
            for part in (part for tile in tiles for part in (tile.title, tile.value, tile.note)):  # Q6: its change too
                needed = part.get_layout().get_pixel_size()[0]
                self.assertLessEqual(needed, part.get_allocated_width(), part.get_text())
                self.assertFalse(part.get_layout().is_ellipsized(), part.get_text())
            rows = {tile.translate_coordinates(window.panel, 0, 0)[1] for tile in tiles}
            room = window.panel.row.get_allocated_width() >= window.panel.row.row_width(equal=False)
            self.assertEqual(len(rows), 1 if room else 2, "they go below one another only if they have to")
            self.picture(window, f"main-letters-{size}-{times}")
            window.destroy()

    def test_every_figure_is_shown(self):
        """None is hidden in a menu, and they stay in one row as long as they can."""
        self.history(2, 60)
        window = self.open()
        panel, tiles = window.panel, list(window.panel.tiles.values())
        self.assertEqual(list(panel.tiles), list(figures.METRICS))
        window.paned.set_position(240)
        settle()
        around = window.get_size()[0] - panel.row.get_allocated_width()
        whole, least = panel.row.row_width(), panel.row.row_width(equal=False)
        for width, rows, alike in ((whole, 1, True), (whole - 1, 1, False), (least, 1, False), (least - 1, 2, True)):
            resize(window, around + width, 720)
            self.assertEqual(panel.row.get_allocated_width(), width)
            widths = [tile.get_allocated_width() for tile in tiles]
            self.assertEqual(len({tile.translate_coordinates(panel, 0, 0)[1] for tile in tiles}), rows, width)
            self.assertEqual(max(widths) - min(widths) <= 1, alike, widths)
            for text in (text for tile in tiles for text in (tile.title, tile.value, tile.note)):
                self.assertFalse(text.get_layout().is_ellipsized(), text.get_text())
            self.picture(window, f"main-figures-{width}")
        panel.tiles["issues"].clicked()
        self.assertEqual((panel.metric, panel.title.get_text()), ("issues", "Open issues"))

    def test_no_percentage_of_others_beside_a_sum(self):  # H2
        self.history(2, 365)
        store = open_history()
        week = (utc_now().date() - timedelta(days=6)).isoformat()
        with store.writing():
            store.connection.execute("UPDATE traffic SET views = views * 90 WHERE repository = 2")
            store.connection.execute("DELETE FROM traffic WHERE repository = 2 AND day < ?", (week,))
        store.close()
        for theme, size in itertools.product(("light", "dark"), ((1100, 720), (900, 600))):
            self.settings["theme"] = theme
            window = self.open(*size)
            tile = window.panel.tiles["views"]
            self.assertEqual(tile.note.get_text(), "")
            self.assertIn("alpha", tile.value.get_label(), "a number that is not complete is pale")
            self.assertNotIn("alpha", window.panel.tiles["stars"].value.get_label())
            self.assertRegex(window.panel.note.get_text(), r"^[\d,]+ · 1 of 2 repositories before \d+ \w+$")
            self.assertIn(
                "Not compared with the 30 days before: not enough is known of tide-clock", tile.get_tooltip_text()
            )
            self.picture(window, f"main-no-percentage-{theme}-{size[0]}")
            window.destroy()


class Sizes(Windows):
    """The lines that can be dragged, and what the window remembers of them."""

    def drag(self, split, pixels):
        split.set_position(split.get_position() + pixels)  # what GTK does under the pointer
        settle()

    def sizes(self, window):
        chart, lists = window.panel.split.get_children()
        return window.list.get_allocated_width(), chart.get_allocated_height(), lists.get_allocated_height()

    def test_more_room_for_the_activity(self):
        self.history(9, 60)
        window = self.open(1100, 860)  # with large letters too, the chart is then well above its smallest height
        names, chart, lists = self.sizes(window)
        self.drag(window.panel.split, -30)
        self.assertEqual(self.sizes(window), (names, chart - 30, lists + 30))
        for step in (-1, -1, 1, -9):  # little by little, as with the mouse
            self.drag(window.panel.split, step)
        self.assertEqual(self.sizes(window), (names, chart - 40, lists + 40))
        self.picture(window, "main-dragged")
        wait(lambda: config.load()["layout"].get("lists") == lists + 40)  # the session may end with the window open
        window.list.select(window.repositories[0].id)  # the same for each repository
        settle()
        self.assertEqual(self.sizes(window)[2], lists + 40)
        self.drag(window.paned, 45)
        resize(window, 1100, 890)  # the chart and the figures take what is added
        self.assertEqual(self.sizes(window)[::2], (names + 45, lists + 40))
        window.destroy()

        self.settings = config.load()
        window = self.open(0)
        self.assertEqual(window.get_size(), (1100, 890))
        self.assertEqual(self.sizes(window)[::2], (names + 45, lists + 40))
        window.show_preferences("Appearance")
        find_button(window.preferences, "Back to the usual sizes").clicked()
        settle()
        window.preferences.destroy()
        self.assertEqual(self.sizes(window)[0], names)
        self.assertLess(self.sizes(window)[2], lists + 40)
        window.destroy()
        self.assertFalse({"list", "lists"} & set(config.load()["layout"]))

    def test_the_tab_key_goes_down(self):  # Q9
        """From the figures to the chart, then to the activity, whatever the height of each."""
        self.history(9, 60)
        window = self.open(1100, 860)
        chart, lists = window.panel.split.get_children()
        for pixels in (0, 150):
            self.drag(window.panel.split, pixels)
            window.panel.tiles["pulls"].grab_focus()  # the last one
            met = []
            for _ in range(3):
                window.child_focus(Gtk.DirectionType.TAB_FORWARD)
                met += [one for one in (chart, lists) if window.get_focus().is_ancestor(one)]
            self.assertEqual(met, [chart, chart, lists])  # its unit, the chart itself, the last event

    def test_a_part_never_disappears(self):
        self.history(9, 60)
        self.settings["layout"] = {"width": 1100, "height": 720, "list": 5000, "lists": 5000}
        window = self.open(0)
        self.assertEqual(window.get_size(), (1100, 720))
        names, chart, lists = self.sizes(window)
        self.assertGreaterEqual(1100 - names, window.panel.get_preferred_width()[0])
        self.assertGreaterEqual(chart, module_chart.HEIGHT)
        self.drag(window.panel.split, 5000)
        self.drag(window.paned, -5000)
        self.assertGreaterEqual(self.sizes(window)[0], 150)
        self.assertGreaterEqual(self.sizes(window)[2], 90)

    def test_first_size(self):
        """Wide enough for all the figures in one row, on the screen of the tests: 1366 pixels."""
        self.history(3, 60)
        window = self.open(0)
        row = window.panel.row
        self.assertGreaterEqual(row.get_allocated_width(), row.row_width(equal=False))
        self.assertLessEqual(window.get_size()[0], 1366)
        window.destroy()
        self.assertNotIn("width", config.load()["layout"], "nobody chose it: it will follow what there is to show")
        for wrong in ({"width": 1, "height": 1}, {"width": 90000, "height": 90000}, {"width": -4}):
            window.destroy()
            self.settings["layout"] = wrong
            window = self.open(0)
            self.assertTrue(400 <= window.get_size()[0] <= 1366 and 300 <= window.get_size()[1] <= 900, wrong)

    def test_maximized(self):
        """The size that it had before is kept too."""
        self.history(3, 60)
        asked = []
        self.replace(module.Window, "maximize", lambda window: asked.append(window))  # it takes a window manager
        window = self.open(1000, 650)
        window.destroy()
        self.settings = config.load()
        window = self.open(0)
        self.assertEqual((window.get_size(), asked), ((1000, 650), []))
        self.replace(window, "is_maximized", lambda: True)
        resize(window, 1300, 850)
        window.destroy()
        self.settings = config.load()
        window = self.open(0)
        self.assertEqual((window.get_size(), asked), ((1000, 650), [window]))

    def test_letters_made_larger(self):
        """While the window is open: the names are whole at once, and not only at the next start."""
        self.history(3, 60)
        window = self.open(1300, 720)
        settings, view = Gtk.Settings.get_default(), window.list.names
        self.addCleanup(settings.reset_property, "gtk-font-name")
        for letters in ("Sans 10", "Sans 16"):
            settings.props.gtk_font_name = letters
            settle()
            bold = view.create_pango_layout("")
            bold.set_markup("<b>All repositories</b>")
            self.assertGreater(view.get_column(0).get_width(), bold.get_pixel_size()[0] + 12, letters)

    def test_all_the_columns(self):
        """As many as there are figures, then their bar; and the names keep half of the room if they need it."""
        self.history(8, 60, long_names=True)
        window = self.open(1300, 720)
        window.show_preferences("Appearance")
        for check in window.preferences.columns.values():
            check.set_active(True)
        window.preferences.destroy()
        settle()
        names, numbers = window.list.names, window.list.numbers
        self.assertEqual(len(numbers.get_columns()), len(figures.METRICS))
        self.assertEqual(config.load()["columns"], list(figures.METRICS))
        bar = window.list.right.get_hadjustment()
        self.assertGreater(bar.get_upper(), bar.get_page_size())
        self.assertGreater(names.get_allocated_width(), 200)  # 150 at least
        self.assertGreaterEqual(window.panel.get_allocated_width(), window.panel.get_preferred_width()[0])
        self.picture(window, "main-every-column")
        window.settings["columns"] = ["views"]
        window.settings_changed("columns")
        settle()
        self.assertLessEqual(bar.get_upper(), bar.get_page_size())
        longest = max((r.short for r in window.repositories), key=len)[:LONGEST]
        needed = names.create_pango_layout(longest).get_pixel_size()[0]
        self.assertGreater(names.get_column(0).get_width(), needed)

    def test_the_names_stay_beside_their_figures(self):
        """The two halves of the list are one: same rows at the same height, same choice, and one bar for both."""
        settings = Gtk.Settings.get_default()
        self.addCleanup(settings.reset_property, "gtk-overlay-scrolling")
        self.history(24, 60)
        self.settings["columns"] = list(figures.METRICS)
        for over in (True, False):  # the bars are over what they move, or have a place of their own
            settings.props.gtk_overlay_scrolling = over
            with self.subTest(over=over):
                self.check_halves(self.open(1100, 720))

    def test_where_people_write_from_right_to_left(self):
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)  # GTK does it when it starts in these languages
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        importlib.reload(module_gtk)
        self.history(3, 60)
        window = self.open()
        self.assertEqual({Gtk.Widget.get_direction(one) for one in every(window, Gtk.Widget)}, {Gtk.TextDirection.LTR})
        self.assertLess(window.list.translate_coordinates(window, 0, 0)[0], 5, "the list is on the left")

    def test_digits_of_another_font(self):
        """Some fonts have no digits, or no letters: those of another font may be higher."""
        self.history(12, 60)
        window = self.open()
        shown = window.list
        for column in shown.numbers.get_columns():
            column.get_cells()[-1].set_property("font", "Sans 17")
        for title in every(shown.numbers.get_column(0).get_button(), Gtk.Label):
            title.set_markup(f"<span size='xx-large'>{title.get_text()}</span>")
        window.reload()
        settle()
        last, places = Gtk.TreePath([len(shown.sorted) - 1]), []
        for view in (shown.names, shown.numbers):
            area = view.get_background_area(last, view.get_column(0))
            places.append((area.height, view.convert_bin_window_to_widget_coords(0, area.y)[1]))
        self.assertEqual(places[0], places[1])
        self.assertGreater(places[0][1], 200)

    def check_halves(self, window):
        shown = window.list
        names, numbers, across = shown.names, shown.numbers, shown.right.get_hadjustment()
        down = shown.right.get_vadjustment()
        places = shown.names.get_column(0).get_width(), shown.names.translate_coordinates(window, 0, 0)
        title = names.get_column(0).get_button().get_style_context()
        self.assertEqual(title.get_border(Gtk.StateFlags.NORMAL).right, 1, "the arrow of the next one seems to be here")

        def heights(view):
            rows = range(len(shown.sorted))
            areas = [view.get_background_area(Gtk.TreePath([row]), view.get_column(0)) for row in rows]
            top = view.convert_bin_window_to_widget_coords(0, 0)[1]
            return view.get_allocated_height(), top, [(area.y, area.height) for area in areas]

        def check():
            settle()
            wait(lambda: heights(names) == heights(numbers), limit=5)  # GTK measures the rows little by little
            chosen = [view.get_selection().get_selected_rows()[1] for view in (names, numbers)]
            self.assertEqual(chosen[0], chosen[1])
            self.assertEqual([view.get_cursor()[0] for view in (names, numbers)], [chosen[0][0]] * 2)
            return chosen[0][0].get_indices()[0]

        self.assertEqual(check(), 0)
        across.set_value(across.get_upper())
        down.set_value(100)
        self.assertGreater(across.get_value(), 0)
        numbers.get_selection().select_path(5)
        self.assertEqual(check(), 5)
        self.assertEqual(window.panel.name.get_text(), shown.sorted[5][0].title)
        names.get_selection().select_path(7)
        self.assertEqual(check(), 7)
        self.assertEqual(places, (names.get_column(0).get_width(), names.translate_coordinates(window, 0, 0)))
        self.picture(window, "main-names-stay")
        down.set_value(down.get_upper())
        check()
        window.show_preferences("Appearance")
        for column in window.preferences.columns.values():
            column.set_active(False)
        settle()
        self.assertEqual(shown.left.get_allocated_width() + 2, shown.get_allocated_width())
        self.assertGreater(names.get_allocated_height(), 300)
        window.destroy()


class Help(Windows):
    def test_each_tab_has_its_part(self):
        self.history(1, 3)
        window = self.open()
        window.show_preferences()
        preferences = window.preferences
        self.addCleanup(lambda: window.preferences and window.preferences.destroy())
        titles = [preferences.book.get_tab_label_text(page) for page in preferences.book.get_children()]
        self.assertEqual(titles, list(preferences_module.TABS))
        for title in titles:
            preferences.show_page(title)
            find_button(preferences, "Help").clicked()
            self.assertEqual(window.help.index.get_selected_row().title, preferences_module.TABS[title][1])
        settle()
        self.picture(window.help, "help")
        window.show_help()  # F1: where it was
        self.assertEqual(window.help.index.get_selected_row().title, preferences_module.TABS[title][1])
        pages = window.help

        def at_its_part():
            top = pages.parts[pages.index.get_selected_row().title].translate_coordinates(pages.page, 0, 0)
            return top and pages.scroll.get_vadjustment().get_value() == top[1] - 10

        wait(at_its_part)
        for key, step in (
            (Gdk.KEY_Up, -1),
            (Gdk.KEY_Up, -1),
            (Gdk.KEY_Down, 1),
        ):  # they show each part, as a click does
            number = pages.index.get_selected_row().get_index()
            pages.index.get_selected_row().grab_focus()
            Gtk.bindings_activate(pages.index, key, 0)
            self.assertEqual(pages.index.get_selected_row().get_index(), number + step)
            wait(at_its_part)
        Gtk.accel_groups_activate(window.help, Gdk.KEY_Escape, 0)
        self.assertIsNone(window.help)

    def test_with_the_keyboard_only(self):
        """Some parts are longer than the page."""
        self.history(1, 3)
        window = self.open()
        window.show_preferences("Local clones")
        self.addCleanup(lambda: window.preferences and window.preferences.destroy())
        find_button(window.preferences, "Help").clicked()
        pages, bar = window.help, window.help.scroll.get_vadjustment()
        settle()
        shown = pages.index.get_selected_row()
        self.assertEqual((shown.title, pages.get_focus()), ("Local clones", shown))
        Gtk.bindings_activate(pages.index, Gdk.KEY_Down, 0)
        shown = pages.index.get_row_at_index(shown.get_index() + 1)
        self.assertIs(pages.index.get_selected_row(), shown)
        settle()
        for key, pages_down in ((Gdk.KEY_Page_Down, 1), (Gdk.KEY_space, 1), (Gdk.KEY_Page_Up, -1)):
            wanted = bar.get_value() + pages_down * bar.get_page_increment()
            Gtk.accel_groups_activate(pages, key, 0)
            wait(lambda wanted=wanted: abs(bar.get_value() - wanted) < 1)
            self.assertIs(pages.index.get_selected_row(), shown, "it is read further")
            settle()

    def test_links(self):
        self.history(1, 3)
        window = self.open()
        window.show_help()
        pages, seen = window.help, []
        for text in every(pages.page, Gtk.Label):
            for address in re.findall(r'<a href="([^"]+)">', text.get_label()):
                pages.show_section("The figures")
                self.opened.clear()
                text.emit("activate-link", address)
                title = pages.index.get_selected_row().title
                if "://" in address:
                    self.assertEqual(self.opened, [address])
                elif address.startswith("#"):
                    self.assertEqual(markdown.anchor(title), address[1:])
                else:
                    self.assertIn(title, ("Changelog", "Security policy"))
                seen.append(address)
        self.assertGreater(len(seen), 5)
        window.destroy()
        self.assertFalse(pages.get_mapped(), "it is closed with the window")

    def test_it_is_never_blocked(self):
        """It can be read beside the preferences of the first start, or a message, that block the other windows."""
        self.settings["ready"] = False
        window = self.open()
        page = every(window.stack.get_visible_child(), Gtk.ScrolledWindow)[0]
        resize(window, 700, 300)
        self.assertGreater(scroll(page), 0)
        page.get_vadjustment().set_value(0)
        window.show_preferences("Data")
        find_button(window.preferences, "Help").clicked()
        wait(window.help.get_mapped)
        settle()
        self.assertEqual(scroll(page), 0, "the preferences block this window")
        window.help.scroll.get_vadjustment().set_value(0)
        self.assertGreater(scroll(window.help.scroll), 0)
        window.preferences.destroy()

    def test_it_leaves_the_memory(self):
        """Once it is closed. Its texts are long: each time, two megabytes would stay there."""
        self.history(1, 3)
        window = self.open()
        window.show_help()
        settle()
        closed = weakref.ref(window.help)
        window.help.destroy()
        for _ in range(3):
            settle(0.02)
            gc.collect()
        self.assertIsNone(closed())

    def test_it_opens_soon(self):
        """GTK also measures a text at its smallest width: with one letter in each line, all of it takes seconds."""
        self.history(1, 3)
        window = self.open()
        window.show_help()
        texts = [text for text in every(window.help.page, Gtk.Label) if text.get_line_wrap()]
        self.assertGreater(len(texts), 100)
        self.assertEqual([text.get_text() for text in texts if text.get_width_chars() < 8], [])

    def test_a_copy_without_its_documents(self):
        self.history(1, 3)
        window = self.open()
        self.replace(config, "PROGRAM", self.folder)
        window.show_help("The window")
        self.assertEqual(self.opened, [f"{PAGE}#readme"])
        self.assertIsNone(window.help)


class Letters(Windows):
    def test_every_text_of_the_chart_is_whole(self):  # K2
        """Inside the chart, and never one over the other, whatever the letters and the numbers."""
        self.history(3, 400)
        drawn, show = [], module_chart.PangoCairo.show_layout

        def record(cairo, layout):
            (x, y), ink = cairo.get_current_point(), layout.get_pixel_extents()[0]
            drawn.append((layout.get_text(), x + ink.x, y + ink.y, x + ink.x + ink.width, y + ink.y + ink.height))
            show(cairo, layout)

        self.replace(module_chart, "PangoCairo", mock.Mock(show_layout=record))
        desktop = Gtk.Settings.get_default()
        for name in ("gtk-xft-dpi", "gtk-font-name"):
            self.addCleanup(desktop.set_property, name, desktop.get_property(name))
        fonts = (desktop.props.gtk_font_name, "DejaVu Sans 11")  # the second one is smaller in its line

        def look(chart, what):
            width, height = chart.get_allocated_width(), chart.get_allocated_height()
            drawn.clear()
            chart.draw(cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)))
            self.assertTrue(drawn, what)
            for text, left, top, right, bottom in drawn:
                inside = left >= 0 and top >= 0 and right <= width and bottom <= height
                self.assertTrue(inside, (text, left, top, right, bottom, width, height, what))
            for one, other in itertools.combinations(drawn, 2):
                apart = one[3] <= other[1] or other[3] <= one[1] or one[4] <= other[2] or other[4] <= one[2]
                self.assertTrue(apart, (one, other, what))
            if chart.pointed is not None and not chart.drawing.empty:
                texts, box = [one[0] for one in drawn], chart._place_note()[1]
                start = next(n for n, text in enumerate(texts) if text.startswith(f"{chart.drawing.title}: "))
                for text, left, top, right, bottom in drawn[start:]:  # all that is said under the pointer
                    inside = left > box[0] and top > box[1] and right < box[2] and bottom < box[3]
                    self.assertTrue(inside, (text, left, top, right, bottom, box, what))

        for size, font in ((1, 0), (1.25, 1), (1.5, 0), (2, 0), (2, 1)):
            desktop.props.gtk_xft_dpi, desktop.props.gtk_font_name = int(96 * 1024 * size), fonts[font]
            window = self.open(900, 600)
            chart, today = window.panel.chart, window.panel.today
            for times in (1, 7000):
                for repository, metric in itertools.product(window.repositories, ("views", "stars", "downloads")):
                    known = repository.series[metric]
                    repository.series[metric] = {day: value * times for day, value in known.items()}
                for period, metric in itertools.product(figures.PERIODS, ("views", "visitors", "downloads")):
                    drawing = figures.drawing(window.repositories, metric, period, today)
                    chart.show_drawing(drawing, "")
                    for pointed in (None, len(chart.slots) // 2, len(chart.slots) - 1):
                        chart.pointed = pointed
                        look(chart, (times, size, font, period, metric, pointed))
            names = [f"Version {number}, {'quite ' * number * 5}" for number in range(9)]
            drawing.marks[:] = [(chart.slots[-1][0], name) for name in names]
            chart.show_drawing(drawing, "")
            chart.pointed = len(chart.slots) - 1
            look(chart, (size, font, "releases"))
            chart.show_drawing(dataclasses.replace(drawing, names=["long-name-" * 10] * 3), "")
            look(chart, (size, font, "long names"))
            chart.show_drawing(
                dataclasses.replace(drawing, names=[], marks=drawing.marks[6:7]), ""
            )  # only one repository
            look(chart, (size, font, "long release"))
            self.assertTrue(chart._note_layouts()[1][1].is_ellipsized(), "cut, rather than left out")
            chart.pointed = None
            chart.show_drawing(dataclasses.replace(drawing, empty="It is not allowed, and this is why. " * 12), "")
            settle()  # it may need more room
            look(chart, (size, font, "sentence"))
            window.destroy()

    def test_what_is_said_under_the_pointer(self):
        """What the number is, what makes it, and apart from this the releases, which are something else."""
        self.history(3, 60)
        window = self.open(1300, 900)
        chart, today = window.panel.chart, window.panel.today
        day = today - timedelta(days=3)

        def said(repositories, metric="clones", releases=1, unit="day", limits=()):
            drawing = figures.drawing(repositories, metric, "30", today, unit)
            drawing.marks[:] = [(day, f"Version {number}") for number in range(releases)]
            chart.show_drawing(drawing, "")
            chart.pointed = next(n for n, (first, last) in enumerate(chart.slots) if first <= day <= last)
            return chart.note(*limits)

        def one(number, value):
            series = dict.fromkeys(figures.METRICS, {day: value, today: value})
            row = {"no_traffic": None, "permission": "ADMIN", "gone": None}
            return figures.Repository(number, f"octo/r{number}", row, figures.OLDEST, series, dict.fromkeys(series, ()))

        many = [one(number, 10 * number) for number in range(12)]
        when = words.day(day)
        published = ["▾ 1 release published this day", "Version 0"]
        self.assertEqual(said(many[:3]), (["Clones: 30", when, "r2: 20", "r1: 10"], published))
        self.assertEqual(said(many[1:2]), (["Clones: 10", when], published))
        self.assertEqual(said(many[:3], releases=0), (["Clones: 30", when, "r2: 20", "r1: 10"], []))
        self.assertEqual(said(many)[0][2:], [*(f"r{n}: {10 * n}" for n in range(11, 3, -1)), "3 others: 60"])
        self.assertEqual(said(many[:10])[0][-1], "r1: 10", "a line that says “1 other” would take its place")
        self.assertEqual(said(many, limits=(0, 0)), (["Clones: 660", when], published[:1]))
        names = [f"Version {number}" for number in range(6)]
        self.assertEqual(said(many, releases=6)[1], ["▾ 6 releases published this day", *names[:4], "and 2 more"])
        self.assertEqual(said(many, releases=5)[1][1:], names[:5])
        lines, published = said(many[:3], "cloners", unit="month")
        self.assertEqual((lines[0], lines[2]), ("Cloners/day: 30", "average per day"))
        self.assertEqual(published[0], "▾ 1 release published in these days")
        many[2].series = dict.fromkeys(figures.METRICS, {today: 20})
        self.assertEqual(
            said(many[:3], "stars", unit="total")[0],
            ["Stars: 30", when, "2 of 3 repositories known", "r2: 20 (not known this day)", "r1: 10"],
        )
        self.assertEqual(said(many[:3])[0][2:], ["2 of 3 repositories known", "r1: 10"])
        many[1].series = many[2].series
        self.assertEqual(said(many[1:3])[0], ["Clones: unknown", when])
        chart.grab_focus()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.window, event.keyval = window.get_window(), Gdk.KEY_Right
        chart.event(event)
        self.assertRegex(chart.get_accessible().get_description(), r"^Clones: not known yet, \d+ \w+ \d{4}$")

    def test_what_is_cut_is_told_whole(self):
        """Where there is not enough room for a text, it ends with “…” and a tooltip has all of it."""
        self.history(6, 400, organisation=True)
        with contextlib.closing(open_history()) as store, store.writing():
            store.connection.execute("DELETE FROM sources WHERE repository = 3 AND name != ''")  # nobody came
            store.connection.execute("UPDATE repositories SET permission = 'READ' WHERE id = 4")
        desktop = Gtk.Settings.get_default()
        self.addCleanup(desktop.set_property, "gtk-xft-dpi", desktop.props.gtk_xft_dpi)
        cut = []

        def tooltips(widget):
            while widget:
                yield widget.get_tooltip_text() or ""
                widget = widget.get_parent()

        for size in (1, 1.25, 2):
            desktop.props.gtk_xft_dpi = int(96 * 1024 * size)
            window = self.open()
            for width, number in itertools.product((1300, 900, 700), (EVERYTHING, 1, 3, 4)):
                if window.get_size()[0] != width:
                    resize(window, width, 800)
                window.list.select(number)
                settle(0.05)
                texts = [t for t in every(window, Gtk.Label) if t.get_mapped() and t.get_layout().is_ellipsized()]
                cut += texts
                for text in texts:
                    whole = any(text.get_text() in tooltip for tooltip in tooltips(text))
                    self.assertTrue(whole, (text.get_text(), size, width, number))
            window.destroy()
        self.assertTrue(cut, "nothing was checked")


class Lists(Windows):
    def test_attention(self):
        self.history(9, 30)
        window = self.open()
        items = list(window.attention.items)
        self.assertEqual(window.get_title(), f"{NAME} {VERSION} – 4 items need your attention")
        shown = {item["url"] for item in items}
        seen = [item for item in window.store.attention() if item["url"] in shown]
        self.assertEqual((len(seen), notify.news(seen)), (4, []))  # no notification for what was seen here
        people = [item for item in items if item["kind"] == "waiting"]
        grid = window.attention.grid
        grid.get_child_at(2, 0).clicked()
        self.assertEqual(self.opened, [people[0]["url"]])
        self.assertEqual(grid.get_child_at(2, 2).get_child().get_text(), "Tests failed in 2 repositories")
        self.assertIsNone(grid.get_child_at(2, 3))
        grid.get_child_at(2, 2).clicked()  # it unfolds
        self.assertEqual(grid.get_child_at(2, 4).get_child().get_text(), "Tests failed on main")
        self.picture(window, "main-attention")
        grid.get_child_at(4, 0).clicked()  # Done
        rest = [item["url"] for item in items if item is not people[0]]
        self.assertEqual([item["url"] for item in window.attention.items], rest)
        window.reload()
        self.assertEqual([item["url"] for item in window.attention.items], rest)
        grid.get_child_at(4, 1).clicked()  # the line of the tests, with all that it holds
        self.assertEqual([item["url"] for item in window.attention.items], [people[1]["url"]])
        self.assertEqual(window.get_title(), f"{NAME} {VERSION} – 1 item needs your attention")
        grid.get_child_at(4, 0).clicked()
        self.assertIn("Nothing needs your attention", window.attention.title.get_text())
        self.assertEqual(window.get_title(), f"{NAME} {VERSION}")

    def test_what_was_set_aside_by_mistake(self):
        """Undo brings back the last line, with all that it holds, then the one before; or a new event does."""
        self.history(9, 30)
        window = self.open()
        attention, database = window.attention, window.store.connection

        def state():
            return {item["url"] for item in attention.items}, attention.undo.get_visible()

        def done(row):
            attention.grid.get_child_at(4, row).clicked()

        everything = state()[0]
        first, second = [item["url"] for item in attention.items if item["kind"] == "waiting"]
        self.assertFalse(attention.undo.get_visible())
        done(2)  # the tests that failed in two repositories
        self.assertEqual(state(), ({first, second}, True))
        self.picture(window, "main-undo")
        for click in (window.reload, attention.undo.clicked, window.reload):
            click()
        self.assertEqual(state(), (everything, False))
        for click, left in (
            (lambda: done(0), {first}), (lambda: done(0), {first, second}),
            (attention.undo.clicked, {first}), (attention.undo.clicked, set()),
            (lambda: done(0), {first}), (lambda: done(0), {first, second}),
        ):  # fmt: skip
            click()
            self.assertEqual(state(), (everything - left, bool(left)))
        with window.store.writing():
            database.execute("UPDATE attention SET at = '2099-01-01T00:00:00Z' WHERE url = ?", [second])
        window.reload()
        self.assertEqual(state(), (everything - {first}, True), "it came back by itself")
        attention.undo.clicked()
        self.assertEqual(state(), (everything, False), "the one before")
        database.execute("PRAGMA busy_timeout = 10")

        def refused(click):
            """What is said when the history cannot be written."""
            with contextlib.closing(sqlite3.connect(config.history_file())) as other:
                other.execute("BEGIN IMMEDIATE")
                GLib.idle_add(lambda: click() and None)
                return self.said()

        self.assertIn("could not be set aside", refused(lambda: done(0)))
        self.assertEqual(state(), (everything, False), "there is nothing to bring back")
        done(0)  # the second one, which is the latest since then
        self.assertIn("could not be brought back", refused(attention.undo.clicked))
        self.assertEqual(state(), (everything - {second}, True))
        attention.undo.clicked()
        self.assertEqual(state(), (everything, False), "another try")

    def test_a_search_does_not_forget_the_chosen_repository(self):
        """It may hide it for a while, and the figures may be read again meanwhile."""
        self.history(4, 60)
        window = self.open()
        chosen, other = window.repositories[2], window.repositories[0]
        names, numbers = window.list.names, window.list.numbers

        def places():
            return [view.get_selection().get_selected_rows()[1] for view in (names, numbers)]

        def row_of(repository):
            return next(row.path for row in window.list.sorted if row[0].number == repository.id)

        for text, half in itertools.product(("nothing", other.short), (names, numbers)):
            with self.subTest(text):
                window.list.select(EVERYTHING)
                half.set_cursor(row_of(chosen), None, False)  # what a click does
                self.assertEqual(places(), [[row_of(chosen)]] * 2)
                window.list.search(text)
                self.assertEqual(places(), [[], []], "another one seems to be chosen")
                window.reload()
                self.assertEqual((places(), window.panel.name.get_text()), ([[], []], chosen.short))
                window.list.search("")
                self.assertEqual((window.list.current(), window.selected), (chosen.id, chosen.id))
                self.assertEqual(places(), [[row_of(chosen)]] * 2)
        window.list.search(other.short)
        numbers.set_cursor(Gtk.TreePath([0]), None, False)  # another one is chosen in what was found
        window.list.search("")
        self.assertEqual((window.list.current(), window.panel.name.get_text()), (other.id, other.short))
        window._stop_following(other)
        self.assertEqual(window.list.current(), EVERYTHING, "it is not there any more")

    def test_only_one_is_left(self):
        """GTK then takes its row without telling it: the figures must be those of this repository."""
        self.history(2, 60)
        window = self.open()
        stays, leaves = window.repositories
        for chosen in (EVERYTHING, leaves.id, stays.id):
            with self.subTest(chosen=chosen):
                window.list.select(chosen)
                self.assertEqual(window.selected, chosen)
                window._stop_following(leaves)
                self.assertEqual(len(window.list.sorted), 1)
                shown = window.list.current(), window.selected, window.panel.name.get_text()
                self.assertEqual(shown, (stays.id, stays.id, stays.short))
                window._follow_again()
                self.assertEqual((len(window.list.sorted), window.list.current()), (3, stays.id))

    def test_search_without_result(self):
        self.history(2, 30)
        window = self.open()
        self.assertFalse(window.list.nothing.get_visible())
        window.search.grab_focus()
        window.search.set_text("<zeppelin>")
        wait(window.list.nothing.get_visible)
        self.assertEqual(window.list.nothing.get_text(), "No repository has “<zeppelin>” in its name.")
        self.picture(window, "main-search-nothing")
        window.search.emit("activate")
        self.assertEqual(window.get_focus(), window.search, "nothing was chosen: the name can be corrected at once")
        window.search.set_text("tide")
        wait(lambda: not window.list.nothing.get_visible())

    def test_the_keys_of_the_search(self):
        """Enter chooses what was found, and Escape shows all of them again, wherever the keyboard is."""
        self.history(2, 30)
        window = self.open()

        def seen():
            return window.search.get_text(), len(window.list.sorted), window.get_focus()

        def escape():
            return Gtk.accel_groups_activate(window, Gdk.KEY_Escape, 0)

        everything = "", 3, window.list.names
        self.assertFalse(escape(), "it is left to the others")
        window.search.grab_focus()
        window.search.set_text("tide")
        self.assertTrue(escape())
        wait(lambda: seen() == everything)
        self.assertEqual(window.panel.name.get_text(), "All repositories")
        for before in (window.search.grab_focus, lambda: None):  # back in the search, or still in the list
            window.search.grab_focus()
            window.search.set_text("tide")
            window.search.emit("activate")  # at once after the last letter
            self.assertEqual((window.panel.name.get_text(), seen()), ("tide-clock", ("tide", 1, window.list.names)))
            before()
            self.assertTrue(escape())
            wait(lambda: seen() == everything)
            self.assertEqual(window.panel.name.get_text(), "tide-clock", "it stays chosen")
        window.search.grab_focus()
        self.assertTrue(escape())
        self.assertEqual(seen(), everything, "without any search: back to the list")

    def test_a_long_list_stays_where_it_was_scrolled(self):  # U11
        """While figures are read, several times in a collection, whatever is chosen."""
        self.history(40, 10)
        window = self.open(1000, 500)
        bar = window.list.right.get_vadjustment()
        known = [repository.id for repository in window.repositories]
        for chosen in (EVERYTHING, known[-1]):
            window.list.select(chosen)
            settle()  # GTK scrolls to it a moment later
            for place in (200, 350):
                bar.set_value(place)
                for only in ((), known[:3], (chosen,)):
                    window.reload(only=only)
                    settle(0.02)
                    self.assertEqual((bar.get_value(), window.list.current()), (place, chosen))
        first = window.list.sorted[0][0].number
        window.list.select(first)
        wait(lambda: not bar.get_value())  # another choice is shown, by an animation
        for view in (window.list.names, window.list.numbers):
            self.assertTrue(view.get_selection().path_is_selected(Gtk.TreePath([0])))

    def test_the_choice_is_not_that_of_the_keyboard(self):  # U10
        """The search hides the repository that is looked at, and the button that had the keyboard goes away."""
        self.history(3, 30)
        window = self.open()
        chosen = next(repository for repository in window.repositories if repository.short == "tide-clock")
        window.list.select(chosen.id)
        for text in ("nothing-like-this", "paper"):
            window.list.search(text)
            window.set_focus(None)
            window.reload()
            self.assertIs(window.get_focus(), window.list.names)
            self.assertEqual((window.panel.name.get_text(), window.list.current()), ("tide-clock", None), text)
        window.list.search("")
        self.assertEqual((window.panel.name.get_text(), window.list.current()), ("tide-clock", chosen.id))
        halves = [view.get_selection().get_selected()[1] for view in (window.list.names, window.list.numbers)]
        self.assertEqual([window.list.sorted[row][0].number for row in halves], [chosen.id, chosen.id])
        window.list.search("paper")
        window.list.take_keyboard()  # it is on this row, which is not chosen yet
        self.assertIsNone(window.list.current())
        window.list.numbers.get_selection().select_path(Gtk.TreePath([0]))  # a click on its figures
        self.assertEqual(window.panel.name.get_text(), "paper-lantern")
        self.assertTrue(window.list.names.get_selection().path_is_selected(Gtk.TreePath([0])))

    def test_what_had_the_keyboard_goes_away(self):
        """GTK would give it to nobody: one would have to begin again at the top of the window."""
        self.history(3, 30)
        window = self.open()
        names, attention = window.list.names, window.attention

        def use(widget, action=None):
            """Then who has the keyboard."""
            widget.grab_focus()
            self.assertIs(window.get_focus(), widget)
            (action or widget.clicked)()
            settle()
            return window.get_focus()

        while attention.items:
            last = use(find_button(attention.grid, "Done"))
        self.assertIs(last, names)
        self.assertIs(use(attention.undo), attention.undo, "there is more")
        while attention.undo.get_visible():
            last = use(attention.undo)
        self.assertIs(last, names)
        window._stop_following(window.repositories[0])
        self.assertIs(use(find_button(window.messages, "OK")), names)
        for then in (window.refresh, window.search):  # it is enabled at the end of the collection
            self.assertIsNone(use(window.refresh, lambda: window.refresh.set_sensitive(False)), "it comes back")
            if then is window.search:
                then.grab_focus()  # in the meantime
            window.refresh.set_sensitive(True)
            settle()
            self.assertIs(window.get_focus(), then)

    def test_order(self):
        """The largest figures first. It is remembered, and stays that of its figure when other columns are chosen."""
        self.history(5, 90)
        window = self.open()

        def check(key, down):
            rows = [row[0] for row in window.list.sorted]
            self.assertEqual(rows.pop(0).number, EVERYTHING)
            values = [row.figures[key].number if key in figures.METRICS else row.title for row in rows]
            self.assertEqual(values, sorted(values, reverse=down), key)
            self.assertNotEqual(values, sorted(values, reverse=not down), "nothing was checked")
            columns = *window.list.names.get_columns(), *window.list.numbers.get_columns()
            arrows = [column.get_title() for column in columns if column.get_sort_indicator()]
            self.assertEqual(arrows, [figures.METRICS[key].name if key in figures.METRICS else "Repository"])

        check("views", down=True)
        [name], (_views, downloads, stars) = window.list.names.get_columns(), window.list.numbers.get_columns()
        for column, key, down in (
            (stars, "stars", True), (stars, "stars", False), (stars, "stars", True), (name, "name", False),
            (name, "name", True), (downloads, "downloads", True),
        ):  # fmt: skip
            column.clicked()
            check(key, down)
        self.assertEqual(config.load()["sort"], "-downloads")
        for row in window.list.sorted:
            row[0].figures["stars"] = figures.Figure(7, "7")
        for _ in range(2):  # equals: their names, from A to Z in both orders
            stars.clicked()
            titles = [row[0].title for row in window.list.sorted][1:]
            self.assertEqual(titles, sorted(titles))
        downloads.clicked()
        window.show_preferences("Appearance")
        window.preferences.columns["clones"].set_active(True)  # before the one that sorts
        check("downloads", down=True)
        window.destroy()
        self.settings = config.load()
        window = self.open()
        check("downloads", down=True)
        window.show_preferences("Appearance")
        window.preferences.columns["downloads"].set_active(False)
        check("views", down=True)
        for key in ("views", "clones", "stars"):
            window.preferences.columns[key].set_active(False)
        self.assertEqual([row[0].title for row in window.list.sorted][:2], ["All repositories", "night-train"])

    def test_everything_that_needs_attention(self):
        """The list takes up to half of the window, then it has a bar."""
        self.history(1, 10)
        items = [
            {"url": f"https://github.com/octo/paper-lantern/pull/{number}", "title": f"Change {number}",
             "repository": 1, "name": "octo/paper-lantern", "actor": "alice", "at": stamp(utc_now())}
            for number in range(14)
        ]  # fmt: skip
        with contextlib.closing(open_history()) as store, store.writing():
            store.replace_attention("review", items)
        window = self.open(1100, 720)
        window.attention.toggle.clicked()
        bar = window.attention.scroll.get_vadjustment()
        for height, whole in ((720, False), (1100, True), (500, False), (1100, True)):
            resize(window, 1100, height)
            self.assertEqual(bar.get_upper() <= bar.get_page_size(), whole)
            self.assertLessEqual(window.attention.scroll.get_allocated_height(), height // 2)
            self.picture(window, f"main-attention-{height}")
        resize(window, 1100, 500)
        grid = window.attention.grid

        def held():
            focus = window.get_focus()
            return [grid.child_get_property(focus, side) for side in ("left-attach", "top-attach")]

        grid.get_child_at(4, 9).grab_focus()  # as Tab does: it is then in sight
        settle()
        place = bar.get_value()
        self.assertGreater(place, 0)
        for left in (14, 13, 12):  # with the Space key
            window.get_focus().clicked()
            settle()
            self.assertEqual((len(window.attention.items), held()), (left, [4, 9]), "the line that takes its place")
            self.assertEqual(bar.get_value(), place)
        grid.get_child_at(4, 11).grab_focus()
        for left in (11, 10):
            window.get_focus().clicked()
            self.assertEqual((len(window.attention.items), held()), (left, [4, left - 1]), "the last one")
        about = window.attention.about
        latest = {**items[0], "url": "https://github.com/octo/paper-lantern/pull/99", "at": stamp(utc_now())}
        with contextlib.closing(open_history()) as store, store.writing():
            store.replace_attention("review", [latest, *items])
        window.reload()
        self.assertEqual(window.attention.about, [latest["url"], *about])
        self.assertEqual(held(), [4, 10], "on the same item: the next click would hide another one")

    def test_a_long_activity(self):
        self.history(1, 10)
        url, now = "https://github.com/octo/paper-lantern/issues", utc_now()
        events = [
            {"url": f"{url}/{number}", "kind": "issue", "title": f"Question {number}", "actor": "alice", "text": "",
             "at": stamp(now - timedelta(hours=number))}
            for number in range(150)
        ]  # fmt: skip
        with contextlib.closing(open_history()) as store, store.writing():
            store.save_activity(1, "issue", events, {}, stamp(now))
        window = self.open()
        last = max(
            every(window.panel.activity, Gtk.Label), key=lambda text: text.translate_coordinates(window, 0, 0)[1]
        )
        self.assertEqual(last.get_text(), "The older ones are on GitHub")

    def test_dates_of_the_origins(self):
        """What GitHub said long ago is not shown as if it were of today."""
        self.history(1, 90)
        store = open_history()
        number, today = store.repositories()[0]["id"], utc_now().date()
        store.save_sources(number, "page", today.isoformat(), [])
        store.connection.execute("UPDATE sources SET day = date(day, '-60 days') WHERE kind = 'referrer'")
        store.connection.execute("DELETE FROM cursors WHERE source = 'referrer'")
        store.connection.commit()
        store.close()
        window = self.open()
        panel = window.panel
        window.list.select(number)
        settle()
        self.assertEqual(panel.pages.get_child_at(0, 0).get_text(), "Nothing in the last 14 days")
        read = words.day(today - timedelta(days=60))
        self.assertEqual(panel.headings["referrer"].get_text(), f"Referring sites  14 days before {read}")
        self.picture(window, "main-old-origins")
        resize(window, 760, 720)
        nothing = panel.pages.get_child_at(0, 0)
        self.assertFalse(nothing.get_layout().is_ellipsized(), "it goes to the next line")
        self.assertGreater(nothing.get_layout().get_line_count(), 1)

    def test_repository_of_someone_else(self):
        self.history(1, 60)
        store = open_history()
        store.connection.execute("UPDATE repositories SET permission = 'READ', no_traffic = 'its maintainers only'")
        for table in ("traffic", "events", "attention", "sources", "cursors"):
            store.connection.execute(f"DELETE FROM {table}")
        store.connection.commit()
        store.close()
        window = self.open()
        self.assertNotIn("yet", window.panel.tiles["views"].note.get_text())
        text = window.panel.activity.get_child_at(0, 0).get_text()
        self.assertEqual(text, "It is read in the repositories that you maintain only")
        self.assertEqual(window.attention.title.get_text(), "Nothing needs your attention", "and never will")
        pages = [text for text, _action in window.actions.pages(window.repositories[0])]
        self.assertEqual(pages, ["Open on GitHub", "Issues", "Pull requests", "Releases", "Contributors"])  # Q4
        self.picture(window, "main-not-mine")

    def test_right_click(self):
        self.history(3, 30)
        window = self.open()
        repository = window.repositories[1]
        menu = window.list.menu_of(repository)
        entries = menu.get_children()
        self.assertIn("Traffic", [entry.get_label() for entry in entries])
        entries[1].activate()
        self.assertEqual(self.opened, [f"https://github.com/{repository.name}/issues"])

    def test_a_repository_that_is_no_longer_followed(self):  # Q3
        """What this means is said, and it can be undone."""
        self.history(3, 30)
        window = self.open()
        repository = window.repositories[1]

        def stop():
            menu = window.list.menu_of(repository)
            self.assertEqual(menu.get_children()[-1].get_label(), "Stop following")
            menu.get_children()[-1].activate()
            self.assertEqual((len(window.repositories), window.messages.get_visible()), (2, True))
            self.assertIn(f"{repository.short} is no longer followed. Its history is kept", window.message.get_text())

        stop()
        self.picture(window, "main-no-longer-followed")
        find_button(window.messages, "OK").clicked()
        window.reload()
        self.assertEqual((len(window.repositories), window.messages.get_visible()), (2, False))
        window.show_preferences("Repositories")
        choice = window.preferences.choice
        for again in (
            lambda: find_button(window.messages, "Follow it again").clicked(),
            lambda: choice._toggled(next(row for row in choice.model if row[choice.NUMBER] == repository.id)),
        ):
            window.store.choose(repository.id, True)
            window.reload()
            stop()
            ticked = {row[choice.NUMBER]: row[choice.FOLLOWED] for row in choice.model}
            self.assertFalse(ticked[repository.id], "the open preferences do not know")
            again()
            self.assertEqual((len(window.repositories), window.messages.get_visible()), (3, False))
        stop()
        preferences = window.preferences
        self.replace(preferences, "_agree", lambda *_: True)
        preferences.forgotten.set_active_id(str(repository.id))
        preferences.forget.clicked()
        self.assertFalse(window.messages.get_visible(), "its history is not kept any more")

    def test_no_tooltip_over_a_menu(self):  # Q5
        self.history(3, 30)
        window = self.open()
        view = window.list.names
        area = view.get_cell_area(Gtk.TreePath([2]), view.get_column(0))
        event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        event.window, event.button = view.get_bin_window(), Gdk.BUTTON_SECONDARY
        event.x, event.y = area.x + 9, area.y + 9
        event.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
        x, y = view.convert_bin_window_to_widget_coords(area.x + 9, area.y + 9)
        tooltip = mock.Mock()
        self.replace(view, "set_tooltip_row", lambda *_: None)
        self.assertTrue(window.list._tooltip(view, x, y, False, tooltip))
        self.assertIn("An invented project", tooltip.set_text.call_args[0][0])
        view.event(event)
        self.assertEqual(window.list.current(), window.list.sorted[2][0].number)
        self.assertFalse(window.list._tooltip(view, x, y, False, tooltip))
        [menu] = Gtk.Menu.get_for_attach_widget(view)
        menu.popdown()
        self.assertTrue(window.list._tooltip(view, x, y, False, tooltip))
        menu = mock.Mock()
        self.replace(window.list, "menu_of", lambda _repository: menu)
        self.assertTrue(view.emit("popup-menu"))  # with the keyboard: under its row, wherever the pointer is
        where, row = menu.popup_at_rect.call_args[0][:2]
        self.assertEqual((where, row.y, row.height), (view.get_bin_window(), area.y, area.height))

    def test_local_clone(self):
        self.history(1, 30)
        folder = str(self.folder / "code" / "paper-lantern")
        text = "2 commits behind GitHub · 1 untracked file"
        self.replace(clones, "find", lambda _folders: {"octo/paper-lantern": [folder]})
        self.replace(clones, "state", lambda *_: clones.State(text, can_pull=True))
        pulled = []
        self.replace(clones, "pull", pulled.append)
        window = self.open(900, 600)
        panel = window.panel
        wait(panel.pull.get_visible)
        self.assertIn(text, panel.clone_text.get_text())
        self.assertIn(text, panel.clone_text.get_tooltip_text())
        self.assertFalse(panel.clone_text.get_layout().is_ellipsized())
        self.picture(window, "main-clone")
        settings = Gtk.Settings.get_default()
        self.addCleanup(settings.reset_property, "gtk-font-name")
        settings.props.gtk_font_name = "Sans 13"  # larger letters take two lines
        settle()
        self.assertEqual(panel.clone_text.get_layout().get_line_count(), 2)
        self.assertFalse(panel.clone_text.get_layout().is_ellipsized())
        self.picture(window, "main-clone-large")
        panel.pull.clicked()
        wait(lambda: pulled == [folder] and not panel.pulling)
        wait(lambda: text in panel.clone_text.get_text())
        settle()
        self.replace(window, "is_active", lambda: True)
        self.replace(clones, "state", lambda *_: clones.State("up to date"))  # after a commit in the editor
        window.notify("is-active")
        self.assertIn(text, panel.clone_text.get_text(), "it stays until the new one is known")
        wait(lambda: panel.clone_text.get_text() == "Clone: up to date")
        self.assertFalse(panel.pull.get_visible())

    def test_a_clone_that_an_editor_makes(self):
        """The window asked for it, then finds it when the user comes back. It looks for nothing without a reason."""
        self.history(1, 30)
        folder = str(self.folder / "code" / "paper-lantern")
        looked, there = [], {}
        self.replace(clones, "find", lambda _folders: looked.append(1) or dict(there))
        self.replace(clones, "state", lambda *_: clones.State("up to date"))
        self.replace(launch, "editors", lambda: [launch.EDITORS[0]])
        self.replace(launch, "clone_in_editor", lambda *_: None)
        window = self.open()
        self.replace(window, "is_active", lambda: True)
        wait(lambda: looked == [1])
        window.notify("is-active")
        settle()
        self.assertEqual((looked, window.panel.clone_text.get_text()), ([1], "No local clone"))
        self.assertTrue(window.panel.open_button.get_label().startswith("Clone in "))
        window.panel.open_button.clicked()
        window.notify("is-active")
        wait(lambda: looked == [1, 1])  # the editor has not finished
        until = window.actions.asked
        self.assertGreater(min(until.values()), time.monotonic() + 600)
        window.actions.asked = dict.fromkeys(until, time.monotonic())  # long after: it was cancelled there
        window.notify("is-active")
        settle()
        self.assertEqual(looked, [1, 1])
        window.actions.asked = until
        there["octo/paper-lantern"] = [folder]
        window.notify("is-active")
        wait(lambda: window.panel.clone_text.get_text() == "Clone: up to date")
        self.assertTrue(window.panel.open_button.get_label().startswith("Open in "))
        window.notify("is-active")
        settle()
        self.assertEqual(looked, [1, 1, 1], "it is there")

    def test_one_search_of_the_clones_at_a_time(self):
        """It can take seconds in a large home, and each coming back may ask for one."""
        self.history(1, 30)
        window = self.open()
        window.show_preferences("Local clones")
        wait(lambda: not window.searches)
        looked, go = [], threading.Event()
        self.addCleanup(go.set)
        self.replace(clones, "find", lambda folders: looked.append(folders) or go.wait(20) and {})
        for number in range(5):
            window.settings["folders"] = [f"/code/{number}"]
            window.find_clones()
        settle()
        self.assertEqual(looked, [["/code/0"]])
        go.set()
        wait(lambda: not window.searches)
        settle()
        self.assertEqual(looked, [["/code/0"], ["/code/4"]], "once more for all the others, with what was chosen last")
        window.preferences.destroy()


class State(Windows):
    def test_a_window_that_stays_open(self):
        """Each minute, the ages; at midnight for GitHub, the days. The lines stay in place: one may be in use."""
        self.history(2, 60)
        window = self.open()
        lines = [*window.attention.grid.get_children(), *window.panel.activity.get_children()]
        ages = [one for one in lines if hasattr(one, "moment")]
        self.assertEqual(len(ages), len(window.attention.items) + 4)

        def later(**length):
            class Later(datetime):
                @classmethod
                def now(cls, zone=None):
                    return datetime.now(zone) + timedelta(**length)

            return Later

        self.replace(words, "datetime", later(hours=11))
        window._each_minute()
        self.assertEqual([one.get_text() for one in ages], [words.ago(one.moment) for one in ages])
        self.assertEqual(window.updated.get_text(), "Updated 11 h ago")
        self.assertNotIn("min ago", " ".join(one.get_text() for one in ages))
        window.reload()
        again = [*window.attention.grid.get_children(), *window.panel.activity.get_children()]
        self.assertEqual(again, lines, "nothing new was read")
        today = window.today
        self.replace(module, "datetime", later(days=1))
        window._each_minute()
        self.assertEqual((window.today, window.panel.today), (today + timedelta(days=1),) * 2)

    def test_the_first_collection_was_stopped(self):
        """Before it had read one repository to its end: some figures are there, and it is not complete."""
        self.history(3, 30)
        with contextlib.closing(open_history()) as store:
            for what in ("runs", "cursors WHERE repository = 2", "events WHERE repository = 2"):
                store.connection.execute(f"DELETE FROM {what}")
            now = stamp(utc_now())
            store.save_run(now, now, "octo", 3, 0, "GitHub asks to go slower.", [])
        window = self.open()
        self.assertEqual(window.updated.get_text(), "Not complete yet")
        window.show_preferences("Collection")
        said = window.preferences.state.get_text().splitlines()[:2]
        self.assertEqual(said, ["Not complete yet.", "The last attempt stopped: GitHub asks to go slower."])
        window.list.select(2)
        self.assertEqual(window.panel.activity.get_child_at(0, 0).get_text(), "Not known yet")
        for url in [item["url"] for item in window.attention.items]:
            window.store.connection.execute("DELETE FROM attention WHERE url = ?", (url,))
        window.reload()
        self.assertEqual(window.attention.title.get_text(), "What needs your attention is not known yet")
        window.store.mark_gone(2, "2026-06-15")  # nothing will ever be read of it
        window.reload()
        self.assertEqual(window.attention.title.get_text(), "Nothing needs your attention")

    def test_only_the_repositories_of_others(self):
        """Their messages are never read, but what is asked of you is: this is not known before the first collection."""
        self.history(2, 10)
        now = stamp(utc_now())
        with contextlib.closing(open_history()) as store:
            for what in ("UPDATE repositories SET permission = 'READ'", "DELETE FROM attention", "DELETE FROM runs"):
                store.connection.execute(what)
        window = self.open()
        self.assertEqual(window.attention.title.get_text(), "What needs your attention is not known yet")
        window.store.save_run(now, now, "octo", 2, 2, None, [])
        window.reload()
        self.assertEqual(window.attention.title.get_text(), "Nothing needs your attention")

    def test_collection_keeps_the_selection_and_the_order(self):
        os.environ["GH_TOKEN"] = "invented"
        for name in ("octo/b", "octo/a", "octo/c"):
            self.fake.add(name, views={self.fake.day(1): (30, 9)})
        self.fake.delay = 0.3
        window = self.open()  # nothing is known: it collects without being asked
        said = window.stack.get_visible_child_name(), window.nothing.get_text(), window.choose.get_visible()
        self.assertEqual(said, ("nothing", "Looking for your repositories on GitHub…", False))
        self.fake.delay = 0
        wait(lambda: len(window.repositories) == 3 and not window.following)
        chosen = window.repositories[2].id
        window.list.sorted.set_sort_column_id(0, Gtk.SortType.DESCENDING)
        window.list.select(chosen)
        self.fake.repositories["octo/a"]["views"][self.fake.day(1)] = (50, 9)
        self.fake.delay = 0.05
        window.refresh.clicked()
        self.assertTrue(window.following)
        self.assertFalse(window.refresh.get_sensitive())
        wait(lambda: " of 3" in window.updated.get_text())
        self.picture(window, "main-collecting")
        wait(lambda: not window.following)
        self.assertEqual((window.list.current(), window.selected), (chosen, chosen))
        self.assertEqual([row[0].title for row in window.list.sorted], ["All repositories", "c", "b", "a"])
        self.assertEqual(sum(sum(r.series["views"].values()) for r in window.repositories), 110)

    def test_collection_of_the_timer_is_followed(self):
        self.history(2, 30)
        window = self.open()
        with running.collection():
            running.Progress("2026-06-15T08:00:00Z").plan("figures", 2, 10)
            wait(lambda: window.following)
            wait(lambda: window.updated.get_text() == "Reading the figures, 0 of 2 repositories")
        wait(lambda: not window.following)

    def test_problems_are_said(self):
        os.environ["GH_TOKEN"] = "invented"
        self.fake.add("octo/tool", views={self.fake.day(1): (30, 9)})
        self.fake.failures["traffic/clones"] = 404, "Not Found"
        window = self.open()
        wait(lambda: window.repositories and not window.following)
        self.assertEqual(window.failures.get_label(), "1 incomplete")
        window.failures.clicked()
        self.assertIn("octo/tool, clones", self.said())
        self.fake.failures = {"viewer": (401, "Bad credentials")}
        window.collect()
        wait(lambda: not window.following)
        self.assertTrue(window.messages.get_visible())
        self.assertIn("sign", window.message.get_text())
        self.picture(window, "main-problem")

    def test_a_right_that_is_missing(self):  # J1
        """What GitHub refuses of your own repositories is said, until it is given again."""
        os.environ["GH_TOKEN"] = "invented"
        for name in ("octo/one", "octo/two", "octo/three"):
            self.fake.add(name, views={self.fake.day(1): (30, 9)}, stars={self.fake.day(3): 5})
        window = self.open()
        wait(lambda: len(window.repositories) == 3 and not window.following)
        self.assertFalse(window.messages.get_visible())

        def collect(*refused):
            self.fake.failures = {f"{name}/traffic": NO_RIGHT for name in refused}
            window.collect()
            wait(lambda: not window.following)
            return window.messages.get_visible() and window.message.get_text(), window.panel.note.get_text()

        message, note = collect("one", "two")
        self.assertIn("The traffic of one, two was known and is refused now.", message)
        self.assertIn("with the right to read “Administration”, or remove the variable GH_TOKEN, then", message)
        self.assertEqual(window.failures.get_label(), "2 incomplete")
        self.assertNotIn("maintainers only", note)
        self.picture(window, "main-refused")
        window.failures.clicked()
        self.assertIn("octo/one, octo/two, traffic: GitHub does not allow it", self.said())
        find_button(window.messages, "Preferences").clicked()
        account = every(window.preferences, choices.SignInBox)[0].state
        wait(lambda: "octo/one, traffic: GitHub does not allow it" in account.get_text())
        self.picture(window.preferences, "preferences-refused")
        window.preferences.destroy()

        window.reload()
        find_button(window.messages, "OK").clicked()
        self.assertEqual(collect("one", "two")[0], False, "this was said")
        self.assertEqual(window.failures.get_label(), "2 incomplete", "but it is still so")
        self.assertIn("The traffic of three was known", collect("one", "two", "three")[0])
        self.assertEqual(collect(), (False, "90 · 14 of 30 days"))
        self.assertFalse(window.failures.get_visible())
        self.assertIn("The traffic of one was known", collect("one")[0], "it was given back meanwhile")

    def test_eleven_days_without_collection(self):
        self.history(2, 30)
        store = open_history()
        old = stamp(utc_now() - timedelta(days=11))
        store.connection.execute("UPDATE runs SET started = ?, finished = ?", (old, old))
        store.connection.commit()
        store.close()
        with mock.patch.object(module.Window, "_collect_if_stale"):
            window = self.open()
        self.assertIn("In 3 days, figures will be lost", window.message.get_text())

    def test_no_daily_collection(self):
        self.history(2, 30)
        self.settings["remind_daily"] = True
        window = self.open()
        wait(window.messages.get_visible)
        find_button(window.messages, "Collect every day").clicked()
        self.assertEqual(schedule.state().time, schedule.DEFAULT_TIME)
        self.assertFalse(window.messages.get_visible())

    def test_collection_that_breaks(self):
        """What the history could not keep is said all the same, and it does not begin again at once."""
        self.history(1, 30)
        store = open_history()
        store.connection.execute("UPDATE runs SET started = ?, finished = ?", (self.fake.ago(days=2),) * 2)
        store.connection.commit()
        store.close()
        self.replace(config, "PROGRAM", self.folder)
        (self.folder / "collector.py").write_text("raise SystemExit('The disk is full')")
        window = self.open()  # its figures are old: it collects without being asked
        wait(lambda: window.messages.get_visible() and not window.following)
        self.assertEqual(window.message.get_text(), "The last collection stopped. The disk is full")
        started = []
        self.replace(window, "collect", lambda: started.append(True))
        window._each_minute()
        self.assertEqual(started, [])
        window.tried -= timedelta(minutes=61)
        window._each_minute()
        self.assertEqual(started, [True])

    def test_daily_collection_whose_program_is_gone(self):
        self.history(2, 30)
        with mock.patch.object(config, "PROGRAM", self.folder / "moved"):
            schedule.enable("07:30")
        window = self.open()
        wait(window.messages.get_visible)
        self.assertIn("is not there any more", window.message.get_text())
        self.picture(window, "main-broken-daily")
        find_button(window.messages, "Repair it").clicked()
        wait(lambda: not window.messages.get_visible())
        found = schedule.state()
        self.assertEqual((found.time, found.program), ("07:30", str(ROOT / "collector.py")))

    def test_daily_collection_that_uses_other_folders(self):  # M2
        self.history(2, 30)
        elsewhere = {"XDG_DATA_HOME": f"{self.folder}/old", "GH_CONFIG_DIR": "/another/place"}
        with mock.patch.dict(os.environ, elsewhere):
            schedule.enable("07:30")
        window = self.open(900, 600)
        wait(window.messages.get_visible)
        text = (
            "The daily collection uses other folders (XDG_DATA_HOME, GH_CONFIG_DIR): its history is in"
            " ~/old/github-project-monitor."
        )
        self.assertEqual(window.message.get_text(), text)
        self.picture(window, "main-other-folders")
        window.show_preferences("Collection")
        preferences = window.preferences
        wait(preferences.take.get_mapped)
        self.assertIn(text, preferences.mechanism.get_text())
        self.picture(preferences, "preferences-other-folders")
        find_button(preferences, "Repair it").clicked()
        wait(lambda: not preferences.take.get_visible() and not window.messages.get_visible())
        preferences.destroy()
        self.assertEqual((schedule.state().time, schedule.state().elsewhere), ("07:30", ""))
        os.environ["FAKE_MANAGER"] = "GH_CONFIG_DIR=/another/place"  # systemd has it, and this window does not
        window.settings_changed("daily")
        wait(window.messages.get_visible)
        self.assertEqual(window.message.get_text(), "The daily collection uses other folders (GH_CONFIG_DIR).")
        find_button(window.messages, "Repair it").clicked()
        wait(lambda: not window.messages.get_visible())
        self.assertEqual((schedule.state().time, schedule.state().elsewhere), ("07:30", ""))

    def test_settings_written_by_hand(self):
        self.history(2, 30)
        self.settings.update(period="soon", columns=["views", "fame"], theme="pink", editor="ed", terminal="none")
        window = self.open()
        self.assertEqual(window.list.columns, ["views"])
        window.show_preferences()
        window.preferences.destroy()

    def test_damaged_settings(self):
        self.history(2, 30)
        self.replace(config, "save", lambda _: None)
        config.write(config.settings_file(), '{"ready": tru')
        window = self.open()
        self.assertEqual(len(window.repositories), 2)
        self.assertIn("The settings could not be read", window.message.get_text())
        find_button(window.messages, "OK").clicked()
        wait(lambda: window.message.get_text() == module.NO_DAILY and window.messages.get_visible())

    def test_settings_that_cannot_be_written(self):
        self.history(2, 30)
        window = self.open()
        self.replace(config, "save", mock.Mock(side_effect=OSError("Read-only file system")))
        window.periods["7"].set_active(True)
        self.assertIn("Read-only", self.said())
        self.assertEqual(window.settings["period"], "7")

    def test_nothing_followed(self):
        store = open_history()
        store.save_run(stamp(utc_now()), stamp(utc_now()), "octo", 0, 0, None, [])
        store.close()
        window = self.open()
        said = window.stack.get_visible_child_name(), window.nothing.get_text(), window.choose.get_visible()
        self.assertEqual(said, ("nothing", "No repository is followed.", True))
        self.picture(window, "main-nothing")


class Damaged(Windows):
    """Whatever the state of the files, there is a window, it says what is wrong, and its menu can be used."""

    def check_that_the_menu_works(self, window):
        self.assertEqual(window.stack.get_visible_child_name(), "problem")
        self.assertFalse(window.tools.get_visible())
        self.assertFalse(window.problem.get_can_focus())  # else its text would be selected
        Gtk.accel_groups_activate(window, Gdk.KEY_f, Gdk.ModifierType.CONTROL_MASK)
        self.assertFalse(window.search.is_focus(), "it is not shown, and would take the keyboard for nothing")
        preferences, help_page, about_dialog = window.menu.get_children()
        preferences.activate()
        book = window.preferences.book
        titles = [book.get_tab_label_text(page) for page in book.get_children()]
        self.assertEqual(titles, ["Collection", "Notifications", "Appearance", "Tools"])
        wait(window.preferences.daily.get_sensitive)
        window.preferences.daily.set_active(True)
        wait(lambda: schedule.state().time)
        window.preferences.columns["downloads"].set_active(False)
        self.assertEqual(window.stack.get_visible_child_name(), "problem", "there is no list to show")
        settle()
        window.preferences.destroy()
        help_page.activate()
        self.assertIn("If something goes wrong", window.help.parts)
        window.help.destroy()
        self.replace(update, "check", lambda: update.Outcome("Up to date", "", "", ""))
        about_dialog.activate()
        dialogs()[-1].destroy()
        window.collect()  # F5
        window._each_minute()
        self.assertFalse(window.following)

    def test_history_from_a_later_version_before_start(self):
        """It took the place of the empty one while the page of the first start was shown."""
        self.settings["ready"] = False
        os.environ["GH_TOKEN"] = "invented"
        window = self.open()
        page = window.stack.get_visible_child()
        wait(page.start.get_sensitive)
        for file in config.data_folder().glob("history.sqlite3*"):
            file.unlink()
        store = open_history()
        store.connection.execute("PRAGMA user_version = 999")
        store.close()
        page.start.clicked()  # an error that nobody catches would be seen at the end of this test
        window.search.set_text("tide")  # it was being searched for
        Gtk.accel_groups_activate(window, Gdk.KEY_Escape, 0)
        self.assertTrue(window.get_focus().get_mapped(), "what is not shown would take the keyboard for nothing")
        self.check_that_the_menu_works(window)
        window.show_preferences()
        window.find_clones()  # it was running when the history was replaced
        wait(lambda: not window.searches)
        window.preferences.destroy()

    def test_escape_once_the_history_is_lost(self):
        """While something is searched for: there is no list any more to show again."""
        self.history(3, 30)
        window = self.open()
        window.search.set_text("paper")
        wait(lambda: window.list.query)
        for file in config.data_folder().glob("history.sqlite3*"):
            file.unlink()
        store = open_history()
        store.connection.execute("PRAGMA user_version = 999")
        store.close()
        window.reload()
        self.assertEqual(window.stack.get_visible_child_name(), "problem")
        Gtk.accel_groups_activate(window, Gdk.KEY_Escape, 0)  # an error would be seen at the end of this test
        self.assertEqual(window.search.get_text(), "paper")

    def test_history_from_a_later_version(self):
        self.history(1, 3)
        store = open_history()
        version = store.value("PRAGMA user_version")
        store.connection.execute("PRAGMA user_version = 99")
        store.close()
        window = self.open()
        self.assertIn("later version", window.problem.get_text())
        self.assertIn(f"The history was not changed: {config.history_file()}", window.problem.get_text())
        self.picture(window, "damaged-later-version")
        self.check_that_the_menu_works(window)
        with sqlite3.connect(config.history_file()) as connection:
            connection.execute(f"PRAGMA user_version = {version}")
        connection.close()
        find_button(window.stack, "Try again").clicked()
        self.assertEqual((window.stack.get_visible_child_name(), len(window.repositories)), ("content", 1))

    def test_history_that_cannot_be_written(self):
        config.make_folder(config.data_folder().parent)
        config.data_folder().write_text("a file where a folder should be")
        window = self.open()
        self.picture(window, "damaged-no-folder")
        self.check_that_the_menu_works(window)

    def test_history_that_cannot_be_read(self):
        """A new one is started: this is said on the page of the first start too."""
        self.settings["ready"] = False
        config.write(config.history_file(), "garbage" * 1000)
        window = self.open()
        self.assertEqual(window.stack.get_visible_child_name(), "first run")
        self.assertIn("damaged, and there is no good copy of it. A new one was started", window.message.get_text())
        self.picture(window, "damaged-new-history")

    def copied(self):
        """A history with its daily copy, then a page of the file is lost. Returns how to lose it."""
        self.history(2, 60)
        store = open_history()
        opening.make_copy(store, utc_now().date())
        store.close()

        def damage():
            with contextlib.closing(sqlite3.connect(config.history_file())) as connection:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                page = connection.execute("SELECT rootpage FROM sqlite_master WHERE name = 'traffic'").fetchone()[0]
            with open(config.history_file(), "r+b") as file:
                file.seek((page - 1) * 4096)
                file.write(os.urandom(4096))

        return damage

    def check_the_copy(self, window):
        self.assertEqual((window.stack.get_visible_child_name(), len(window.repositories)), ("content", 2))
        self.assertIn("The history was damaged: the copy of", window.message.get_text())
        self.assertTrue(window.store.is_current())
        self.assertGreater(len(window.repositories[0].series["views"]), 50)
        self.assertEqual(dialogs(), [])

    def test_a_copy_takes_the_place_of_a_damaged_history(self):  # H1
        self.copied()()
        window = self.open()
        self.check_the_copy(window)
        self.picture(window, "damaged-copy")
        find_button(window.messages, "OK").clicked()
        [kept] = opening.damaged_files(config.history_file())
        shutil.copyfile(kept, kept.with_name("history-damaged-20250101-080000.sqlite3"))
        window.show_preferences("Data")  # where it is can still be found once the message is closed
        text = f"Damaged, kept until you delete it: ~/data/github-project-monitor/{kept.name} and 1 other."
        self.assertIn(text, window.preferences.about_data.get_text())
        self.picture(window.preferences, "damaged-preferences")
        window.preferences.destroy()

    def test_damaged_while_the_window_is_open(self):
        """The collector finds it and replaces the file: the window shows the new one, without being started again."""
        damage = self.copied()
        os.environ["GH_TOKEN"] = "invented"
        window = self.open()
        damage()
        window.collect()
        wait(lambda: not window.following)
        self.check_the_copy(window)

    def test_damage_met_by_the_window(self):
        damage = self.copied()
        window = self.open()
        damage()
        with contextlib.redirect_stderr(io.StringIO()):
            APPLICATION.failed(sqlite3.DatabaseError, sqlite3.DatabaseError("database disk image is malformed"), None)
        wait(window.messages.get_visible)
        self.check_the_copy(window)

    def test_a_history_that_only_the_window_cannot_read(self):
        """SQLite finds nothing wrong. A copy proves that the file is at fault; without one, nothing is replaced."""
        self.copied()
        with contextlib.closing(sqlite3.connect(config.history_file())) as connection, connection:
            connection.execute("CREATE TABLE other AS SELECT * FROM counts")
            connection.execute("DROP TABLE counts")
            connection.execute("ALTER TABLE other RENAME TO counts")
            connection.execute("UPDATE counts SET day = 'someday' WHERE repository = 1")
        bad = config.history_file().read_bytes()
        window = self.open()
        self.check_the_copy(window)
        window.destroy()
        shutil.rmtree(config.data_folder() / opening.FOLDER)
        config.history_file().write_bytes(bad)
        with mock.patch("traceback.print_exc"):
            window = self.open()
        self.assertIn("Something in it cannot be read, and there is no good copy", window.problem.get_text())
        self.assertEqual(config.history_file().read_bytes(), bad)
        self.check_that_the_menu_works(window)

    def test_collection_that_cannot_start(self):
        """The folder of its lock is a file: nothing can be written in the history about it."""
        self.history(1, 3)
        window = self.open()
        shutil.rmtree(config.state_folder(), ignore_errors=True)
        config.state_folder().write_text("a file where a folder should be")
        window.collect()
        wait(lambda: not window.following)
        self.assertIn("The last collection stopped. File exists", window.message.get_text())

    def test_unexpected_error(self):
        self.history(1, 3)
        with mock.patch.object(figures, "load", side_effect=KeyError("surprise")), mock.patch("traceback.print_exc"):
            window = self.open()
        self.check_that_the_menu_works(window)

    def test_error_after_the_start(self):
        self.history(1, 3)
        self.open()
        self.replace(APPLICATION, "complained", False)
        with contextlib.redirect_stderr(io.StringIO()) as printed:
            for _ in range(2):
                APPLICATION.failed(KeyError, KeyError("surprise"), None)
        self.assertEqual(printed.getvalue().count("KeyError"), 2)
        self.assertIn("surprise", self.said())
        self.assertEqual(dialogs(), [])


class WithPreferences(Windows):
    def open_preferences(self, **options):
        os.environ["GH_TOKEN"] = "invented"
        window = self.open(**options)
        window.show_preferences()
        self.addCleanup(lambda: window.preferences and window.preferences.destroy())
        return window, window.preferences


class PreferencesTabs(WithPreferences):
    def test_every_tab(self):
        self.history(5, 730)
        for number in range(5):
            self.fake.add(f"octo/other-{number}")
        self.fake.organisations = {"octo-guild": None}
        window, preferences = self.open_preferences()
        self.assertIsInstance(preferences, Preferences)
        wait(lambda: preferences.accounts.get_children() and preferences.daily.get_sensitive())
        for number in range(preferences.book.get_n_pages()):
            preferences.book.set_current_page(number)
            title = preferences.book.get_tab_label_text(preferences.book.get_nth_page(number))
            self.picture(preferences, f"preferences-{number}-{title.lower().replace(' ', '-')}")

        self.assertIn("A copy is made every day in", preferences.about_data.get_text())
        preferences.book.set_current_page(0)
        guild = next(c for c in every(preferences, Gtk.CheckButton) if "octo-guild" in (c.get_label() or ""))
        guild.set_active(True)
        self.assertEqual(config.load()["accounts"]["octo-guild"], True)
        find_button(preferences, "Archived repositories too").set_active(True)
        self.assertTrue(config.load()["archived"])
        wait(lambda: not window.following)

        preferences.daily.set_active(True)
        wait(lambda: schedule.state().time == schedule.DEFAULT_TIME)
        wait(preferences.time.get_sensitive)
        preferences.hour.set_active_id("21")
        preferences.minute.set_active_id("35")  # at once: only the last choice counts
        wait(lambda: schedule.state().time == "21:35")
        wait(lambda: "21:35" in preferences.mechanism.get_text())

        preferences.columns["downloads"].set_active(False)
        preferences.columns["forks"].set_active(True)
        self.assertEqual(config.load()["columns"], ["views", "stars", "forks"])
        self.assertEqual(window.list.columns, ["views", "stars", "forks"])

    def test_large_letters_on_a_small_screen(self):
        """All the tabs are in sight if the screen is wide enough for them, and every window can be made small."""
        self.history(7, 60)
        desktop = Gtk.Settings.get_default()
        self.addCleanup(desktop.set_property, "gtk-xft-dpi", desktop.props.gtk_xft_dpi)
        for size, whole in ((1, True), (1.25, True), (3, False)):
            desktop.props.gtk_xft_dpi = int(96 * 1024 * size)
            window, preferences = self.open_preferences()
            book = preferences.book
            settle()
            self.assertEqual(all(book.get_tab_label(page).get_mapped() for page in book.get_children()), whole, size)
            widths = {book.get_tab_label_text(page): page.get_preferred_width()[0] for page in book.get_children()}
            self.assertLess(widths["Notifications"], widths["Appearance"], "a long sentence can take several lines")
            preferences.show_page("Data")
            settle(0.05)
            self.assertTrue(book.get_tab_label(book.get_children()[-1]).get_mapped(), "the others make room for it")
            self.picture(preferences, f"preferences-letters-{size}")
            window.show_help()
            window.show_about()
            settle(0.05)
            for one in (window, window.help, *dialogs()) if whole else ():
                least = one.get_preferred_size()[0]
                told = one.get_title(), size, least.width, least.height
                self.assertTrue(least.width < 1000 and least.height < 700, told)
            window.destroy()

    def test_what_had_the_keyboard_goes_away(self):
        """While something is done, or for good."""
        self.history(3, 30)
        self.settings["folders"] = [str(config.Path.home()), str(config.Path.home() / "other")]
        window, preferences = self.open_preferences()
        wait(lambda: preferences.daily.get_sensitive() and not window.following)
        remove = find_button(preferences.folders, "Remove")
        export = find_button(preferences, "Export…")
        for tab, used, action, then in (
            ("Local clones", preferences.search_again, preferences.search_again.clicked, preferences.search_again),
            ("Local clones", remove, remove.clicked, preferences.book),
            ("Notifications", preferences.example, preferences.example.clicked, preferences.example),
            ("Data", export, lambda: preferences._set_working("Writing the file…"), None),
            ("Data", None, lambda: preferences._set_working(""), export),
            ("Data", None, lambda: preferences._set_working("Writing the file…"), None),
            ("Tools", None, lambda: preferences._set_working(""), preferences.book),  # it is not shown any more
        ):
            preferences.show_page(tab)
            if used:
                used.grab_focus()
                self.assertIs(preferences.get_focus(), used)
            action()
            wait(lambda then=then: preferences.get_focus() is then)
            settle(0.05)
            self.assertIs(preferences.get_focus(), then, tab)
        preferences.child_focus(Gtk.DirectionType.TAB_FORWARD)  # from the name of the tab
        self.assertTrue(preferences.get_focus().is_ancestor(preferences.book.get_nth_page(6)), "to what is in it")

    def test_the_wheel_never_chooses(self):  # Q1
        """It scrolls the page, also when the pointer is over a list of choices."""
        self.history(12, 3)
        window, preferences = self.open_preferences()
        asked = []
        self.replace(preferences, "_choose_folder", lambda *_: asked.append(True))
        wait(preferences.daily.get_sensitive)
        preferences.daily.set_active(True)
        wait(preferences.time.get_sensitive)
        for page in (window.panel, *preferences.book.get_children()):
            if page is not window.panel:
                preferences.book.set_current_page(preferences.book.page_num(page))
                settle(0.05)
            for choices_ in (one for one in every(page, Gtk.ComboBoxText) if one.get_mapped() and one.get_model()):
                before = choices_.get_active_id()
                wheel(choices_)
                self.assertEqual(choices_.get_active_id(), before)
        self.assertEqual((asked, config.load()["clones"], schedule.state().time), ([], {}, schedule.DEFAULT_TIME))
        clones_page = preferences.found.get_ancestor(Gtk.ScrolledWindow)
        self.assertGreater(clones_page.get_vadjustment().get_value(), 0)

    def test_the_list_of_repositories_uses_all_the_room(self):
        self.history(10, 3)
        _window, preferences = self.open_preferences()
        preferences.show_page("Repositories")
        settle()
        bar = preferences.choice.get_vadjustment()
        self.assertLessEqual(bar.get_upper(), bar.get_page_size(), "a bar for ten repositories")
        nothing = (
            preferences.leave.translate_coordinates(preferences.book, 0, 0)[1] - preferences.book.get_allocated_height()
        )
        self.assertLess(nothing, 30, "between the tabs and their buttons")

    def test_repository_of_someone_else(self):
        self.history(1, 30)
        self.fake.add("guild/great-tool", permission="READ", stars={self.fake.day(3): 5})
        window, preferences = self.open_preferences()
        other = every(preferences, choices.OtherRepository)[0]
        other.entry.set_text("https://github.com/guild/great-tool")
        other.button.clicked()
        wait(lambda: any(r.name == "guild/great-tool" and r.series["stars"] for r in window.repositories))
        wait(lambda: not window.following)
        other.entry.set_text("guild/absent")
        other.button.clicked()
        self.assertIn("could not be added", self.said())

    def test_the_tabs_follow_each_other(self):  # Q4
        """And the collection: nothing has to be closed and opened again."""
        for name in ("octo/paper-lantern", "octo/tide-clock", "acme/anvil"):
            self.fake.add(name, views={self.fake.day(1): (30, 9)})
        self.fake.organisations = {"acme": None}
        window, preferences = self.open_preferences()
        choice = preferences.choice
        wait(lambda: preferences.accounts.get_children() and len(window.repositories) == 2 and not window.following)

        def shown():
            """In the three tabs: those with a tick, with a line for a clone, and that can be forgotten."""
            names = (
                [row[choice.NAME] for row in choice.model if row[choice.FOLLOWED]],
                [preferences.found.get_child_at(0, row).get_text() for row in range(len(window.repositories))],
                [row[0] for row in preferences.forgotten.get_model()],
            )
            return tuple({name.split("/")[-1] for name in tab} for tab in names)

        before, everything = {"paper-lantern", "tide-clock"}, {"paper-lantern", "tide-clock", "anvil"}
        self.assertEqual(shown(), (before, before, before))
        preferences.forgotten.set_active(1)
        chosen, lines = preferences.forgotten.get_active_text(), preferences.found.get_children()
        window.reload()
        self.assertEqual(preferences.found.get_children(), lines, "made again for nothing")
        guild = next(c for c in every(preferences, Gtk.CheckButton) if "acme" in (c.get_label() or ""))
        guild.set_active(True)
        wait(lambda: len(window.repositories) == 3 and not window.following)
        self.assertEqual(shown(), (everything, everything, everything))
        self.assertEqual(preferences.forgotten.get_active_text(), chosen)
        choice._toggled(next(row for row in choice.model if row[choice.NAME] == "acme/anvil"))
        self.assertEqual(shown(), (before, before, everything))

    def test_what_is_known_follows_what_is_ticked(self):
        self.history(2, 60)
        with contextlib.closing(open_history()) as store:
            store.connection.execute("DELETE FROM traffic WHERE repository = 2 AND day < date('now', '-30 days')")
            store.connection.commit()
        window, preferences = self.open_preferences()
        before = preferences.state.get_text()
        window._stop_following(window.repositories[1])
        now = preferences.state.get_text()
        self.assertNotEqual(now, before)
        self.assertEqual(now, preferences._collection_state())

    def test_what_is_ticked_is_read_at_once(self):
        """And not the next day only. What was already read today is not read again."""
        for name in ("tool", "copy"):
            self.fake.add(f"octo/{name}", views={self.fake.day(1): (30, 9)}, fork=name == "copy")
        window, preferences = self.open_preferences()
        wait(lambda: preferences.accounts.get_children() and window.repositories and not window.following)
        choice = preferences.choice

        def tick(followed, collections):
            choice._toggled(next(row for row in choice.model if row[choice.NAME] == "copy"))
            wait(lambda: not window.following)
            self.assertEqual([r.short for r in window.repositories], ["copy", "tool"] if followed else ["tool"])
            self.assertTrue(all(r.series["views"] for r in window.repositories))
            self.assertEqual(window.store.value("SELECT count(*) FROM runs"), collections)

        tick(True, 2)
        tick(False, 2)
        tick(True, 2)
        tick(False, 2)
        with window.store.writing():  # it was three days ago
            for table, day in (("counts", "day"), ("recovered", "until")):
                window.store.connection.execute(f"UPDATE {table} SET {day} = date({day}, '-3 days')")
        tick(True, 3)
        self.fake.add("octo/later", views={self.fake.day(1): (30, 9)})
        preferences.sign_in.again.clicked()  # the account has a new one, which is found then
        wait(lambda: len(window.repositories) == 3 and not window.following)
        self.assertTrue(all(r.series["views"] for r in window.repositories))

    def test_a_repository_that_is_forgotten(self):
        """Yours is found again by each collection: it stays in the list without its tick. Another one leaves it."""
        self.history(2, 20, organisation=True)
        window, preferences = self.open_preferences()
        self.replace(preferences, "_agree", lambda *_: True)
        for name, left in (("octo-guild/tide-clock", []), ("octo/paper-lantern", [False])):
            preferences.forgotten.set_active_id(str(window.store.find(name=name)))
            self.assertEqual(preferences.forgotten.get_active_text(), name)
            preferences.forget.clicked()
            self.assertEqual([row["choice"] for row in window.store.repositories() if row["name"] == name], left)
            found = [row[choices.RepositoryChoice.FOLLOWED] for row in preferences.choice.model
                     if row[choices.RepositoryChoice.NAME] == name.split("/")[1]]  # fmt: skip
            self.assertEqual(found, left)

    def test_import_of_a_damaged_file(self):  # G5
        self.history(1, 10)
        window, preferences = self.open_preferences()
        file = self.folder / "history.zip"
        exchange.export(window.store, file)
        damaged = self.folder / "damaged.sqlite3"
        with zipfile.ZipFile(file) as archive:
            damaged.write_bytes(archive.read(exchange.DATABASE))
        with contextlib.closing(sqlite3.connect(damaged)) as connection:
            connection.execute("PRAGMA ignore_check_constraints = ON")
            connection.execute("UPDATE traffic SET day = '2026-13-45' WHERE day = (SELECT max(day) FROM traffic)")
            connection.commit()
        preferences.import_file(damaged)
        self.assertFalse(preferences.book.get_sensitive())
        preferences.response(Gtk.ResponseType.DELETE_EVENT)  # closed too early: it waits for the end
        self.assertIn("“traffic” holds a value that is not possible", self.said())
        self.assertTrue(preferences.book.get_sensitive())
        self.replace(exchange, "preview", mock.Mock(side_effect=RuntimeError("surprise")))
        preferences.import_file(damaged)
        self.assertIn("surprise", self.said())

    def test_export_then_import(self):
        self.history(2, 40)
        window, preferences = self.open_preferences()
        file = str(self.folder / "history.zip")
        exchange.export(window.store, file)
        preferences.import_file(file)
        self.assertIn("Nothing to import", self.said())

        def lose():
            with window.store.writing():
                window.store.connection.execute("DELETE FROM traffic WHERE day > (SELECT min(day) FROM traffic)")

        lose()
        self.replace(preferences, "_agree", lambda *_: True)
        preferences.import_file(file)
        self.assertIn("was imported", self.said())
        self.assertGreater(len(window.repositories[0].series["views"]), 35)
        name = window.repositories[0].name
        preferences.forgotten.set_active_id(str(window.repositories[0].id))
        preferences.forget.clicked()
        self.assertNotIn(name, [r.name for r in window.repositories])
        lose()  # both are in the file, of which only one is followed
        preferences.import_file(file)
        said = self.said()
        self.assertIn(f"Not followed, so not in the window: {name}. See Preferences › Repositories.", said)
        self.assertNotIn(window.repositories[0].name, said)

    def test_own_commands(self):
        self.history(1, 30)
        window, preferences = self.open_preferences()
        combo = next(c for c in every(preferences, Gtk.ComboBoxText) if c.get_accessible().get_name() == "Editor")
        combo.set_active_id("own")
        entry = next(e for e in every(preferences, Gtk.Entry) if e.get_placeholder_text() == "emacs {folder}")
        self.assertTrue(entry.get_visible())
        entry.set_text("my-editor -n")
        self.assertEqual((config.load()["editor"], config.load()["editor_command"]), ("own", "my-editor -n"))

    def test_own_command_when_nothing_is_found(self):
        """It is then the only choice, shown from the start: writing it is choosing it."""
        self.replace(launch, "terminals", lambda: [])
        self.history(1, 30)
        _window, preferences = self.open_preferences()
        entry = next(e for e in every(preferences, Gtk.Entry) if e.get_placeholder_text() == "xterm -e")
        self.assertTrue(entry.get_visible())
        entry.set_text("my-terminal -x")
        self.assertEqual(launch.terminal_command("/code/tool", ["ls"], config.load()), ["my-terminal", "-x", "ls"])


class PreferencesDaily(WithPreferences):
    def test_time_with_its_minutes(self):
        self.history(1, 3)
        schedule.enable("08:17")  # with a command
        _window, preferences = self.open_preferences()
        wait(preferences.time.get_sensitive)
        self.assertEqual((preferences.hour.get_active_id(), preferences.minute.get_active_id()), ("08", "17"))
        self.assertEqual([row[0] for row in preferences.minute.get_model()][2:6], ["10", "15", "17", "20"])
        preferences.hour.set_active_id("10")
        wait(lambda: "10:17" in preferences.mechanism.get_text())
        self.assertEqual(schedule.state().time, "10:17")
        self.replace(schedule, "enable", mock.Mock(side_effect=schedule.Impossible("The disk is full")))
        preferences.minute.set_active_id("40")
        self.assertIn("The disk is full", self.said())
        wait(lambda: preferences.minute.get_active_id() == "17")  # what it still is

    def test_the_time_is_not_forgotten(self):
        """When the daily collection is switched off then on again, here or in the message of the window."""
        self.history(1, 3)
        self.settings["remind_daily"] = True
        window, preferences = self.open_preferences()
        wait(preferences.daily.get_sensitive)
        off = "It is off: the figures are collected only while the window is open. Once it is on, your system starts it"
        self.assertTrue(preferences.mechanism.get_text().startswith(off), preferences.mechanism.get_text())
        preferences.daily.set_active(True)
        wait(preferences.time.get_sensitive)
        self.assertTrue(preferences.mechanism.get_text().startswith("Your system starts it"))
        preferences.hour.set_active_id("11")
        wait(lambda: "11:00" in preferences.mechanism.get_text())
        preferences.daily.set_active(False)
        wait(lambda: not preferences.time.get_sensitive() and not preferences.changes)
        self.assertEqual((schedule.state().time, preferences.hour.get_active_id()), ("", "11"))
        preferences.daily.set_active(True)
        wait(preferences.time.get_sensitive)
        self.assertEqual(schedule.state().time, "11:00")
        preferences.daily.set_active(False)
        wait(window.messages.get_visible)
        self.assertEqual(config.load()["daily_time"], "11:00")
        find_button(window.messages, "Collect every day").clicked()
        self.assertEqual(schedule.state().time, "11:00")
        wait(preferences.daily.get_active)  # what one window changes is seen in the other
        self.assertTrue(preferences.mechanism.get_text().startswith("Your system starts it"))
        self.assertIn("A click on it opens the window", preferences.how.get_text())
        window.settings["daily_time"] = "25:99"  # written by hand
        self.assertEqual(schedule.usual_time(window.settings), schedule.DEFAULT_TIME)

    def test_what_is_read_during_a_change(self):
        """What it was before does not move the switch back, not even for a moment."""
        self.history(1, 3)
        window, preferences = self.open_preferences()
        wait(preferences.daily.get_sensitive)
        before, go, enable = schedule.state(), threading.Event(), schedule.enable
        self.addCleanup(go.set)
        self.replace(schedule, "enable", lambda time: (go.wait(20), enable(time)))
        preferences.daily.set_active(True)
        window._schedule_read(before)
        self.assertTrue(preferences.daily.get_active())
        go.set()
        wait(preferences.time.get_sensitive)
        self.assertEqual((schedule.state().time, preferences.daily.get_active()), (schedule.DEFAULT_TIME, True))

    def test_how_a_notification_comes(self):
        self.history(1, 3)
        _window, preferences = self.open_preferences()
        how = preferences.how
        wait(lambda: "The daily collection is off" in how.get_text())
        preferences.daily.set_active(True)
        wait(lambda: "A click on it opens the window" in how.get_text())
        schedule.disable()
        os.environ["FAKE_SYSTEMD"] = "no"
        for running_, text in ((True, "is off"), (False, "cannot collect every day by itself")):
            self.replace(schedule, "_cron_is_running", lambda running_=running_: running_)
            preferences.show_schedule(schedule.state())
            self.assertIn(text, how.get_text())
        self.replace(schedule, "_cron_is_running", lambda: True)
        schedule.enable("07:30")
        preferences.show_schedule(schedule.state())
        self.assertIn("does not open the window: cron does not know your desktop", how.get_text())
        preferences.show_schedule(schedule.State(schedule.CRON, "07:30", "/moved/collector.py"))
        self.assertIn("does not work any more: no notification will come", how.get_text())

    @unittest.skipUnless(BUS, "there is no bus")
    def test_example_of_a_notification(self):
        self.history(1, 3)
        _window, preferences = self.open_preferences()
        preferences.show_page("Notifications")
        preferences.example.clicked()
        wait(preferences.example.get_sensitive)
        self.assertEqual(preferences.shown.get_text(), preferences_module.NOT_SHOWN)
        received = self.notifications()
        preferences.example.clicked()
        wait(preferences.example.get_sensitive)
        self.assertEqual(preferences.shown.get_text(), preferences_module.SHOWN)
        [(name, _number, _icon, title, text, *_rest)] = received
        self.assertEqual((name, title, text), (NAME, *preferences_module.EXAMPLE))
        self.picture(preferences, "preferences-example")

    def notifications(self):
        """A desktop that shows notifications. Returns those that it receives."""
        received, bus = [], Gio.bus_get_sync(Gio.BusType.SESSION, None)
        kinds = "".join(
            f'<arg type="{kind}" direction="in"/>' for kind in ("s", "u", "s", "s", "s", "as", "a{sv}", "i")
        )
        described = (
            f'<node><interface name="{SERVICE}"><method name="Notify">{kinds}<arg type="u" direction="out"/></method>'
            "</interface></node>"
        )

        def answer(_connection, _sender, _path, _interface, _method, parameters, invocation):
            received.append(parameters.unpack())
            invocation.return_value(GLib.Variant("(u)", (len(received),)))

        interface = Gio.DBusNodeInfo.new_for_xml(described).interfaces[0]
        number = bus.register_object(f"/{SERVICE.replace('.', '/')}", interface, answer, None, None)
        owned = []
        name = Gio.bus_own_name_on_connection(bus, SERVICE, 0, lambda *_: owned.append(True), None)
        self.addCleanup(lambda: (bus.unregister_object(number), Gio.bus_unown_name(name)))
        wait(lambda: owned)
        return received


class PreferencesClones(WithPreferences):
    def clone(self, place, name):
        git = self.folder / place / ".git"
        git.mkdir(parents=True)
        (git / "config").write_text(f'[remote "origin"]\n\turl = https://github.com/octo/{name}.git\n')
        return str(self.folder / place)

    def test_local_clones(self):
        """The same choice for each repository, whatever was found; and what is chosen is used."""
        self.history(4, 10)
        lantern, backup, clock, forge = (
            self.clone("code/lantern", "paper-lantern"),
            self.clone("Documents/copies/of-a-long-time-ago/before-the-new-computer/lantern", "paper-lantern"),
            self.clone(".local/share/tide", "tide-clock"),
            self.clone("one/two/three/four/five/too-deep", "small-forge"),
        )
        window, preferences = self.open_preferences()
        preferences.show_page("Local clones")
        paper, tide, small, night = sorted(window.repositories, key=lambda r: 1000 - r.id, reverse=True)
        wait(lambda: window.actions.found(paper))
        settle()
        rows = {repository.id: row for row, repository in enumerate(window.repositories)}

        def line(repository):
            settle(0.05)
            wait(lambda: preferences.found.get_child_at(0, rows[repository.id]).get_allocated_width() > 1)  # placed
            name, choice, count = (preferences.found.get_child_at(column, rows[repository.id]) for column in range(3))
            self.assertFalse(name.get_layout().is_ellipsized(), name.get_text())
            return choice, count.get_text()

        def shown(repository):
            choice, count = line(repository)
            return choice.get_active_text(), count, [row[0] for row in choice.get_model() if row[1] != "line"]

        self.assertEqual(shown(paper), ("~/code/lantern", "2 found", [
            "~/code/lantern", words.path(backup), "Choose another folder…", "None: do not use any"]))  # fmt: skip
        self.assertEqual(shown(tide)[:2], ("~/.local/share/tide", ""))
        self.assertEqual(shown(small), ("Not found", "", ["Not found", "Choose its folder…"]))
        self.picture(preferences, "preferences-clones")

        line(paper)[0].set_active_id(backup)
        self.assertEqual(window.actions.folders(paper), [backup, lantern])
        line(paper)[0].set_active_id("")
        self.assertEqual((window.actions.folders(paper), shown(paper)[0]), ([], "None: do not use any"))
        window.list.select(paper.id)
        self.assertEqual(window.panel.clone_text.get_text(), "No local clone")

        answers = iter([None, clock, str(self.folder), f"{forge}/.git"])
        self.replace(preferences, "_choose_folder", lambda *_: next(answers))
        line(small)[0].set_active_id(preferences_module.ANOTHER)  # then the question is cancelled
        self.assertEqual(shown(small)[0], "Not found")
        for title, reason in (("~/.local/share/tide", "It is a clone of octo/tide-clock."), ("~", "It is not a clone")):
            line(small)[0].set_active_id(preferences_module.ANOTHER)
            self.assertIn(f"{title} cannot be used\n{reason}", self.said())
            self.assertEqual(shown(small)[0], "Not found")
        line(small)[0].set_active_id(preferences_module.ANOTHER)
        self.assertEqual((window.actions.folders(small), shown(small)[0]), ([forge], words.path(forge)))
        self.assertEqual(config.load()["clones"], {paper.name: "", small.name: forge})
        window.actions.former_names[tide.id] = [paper.name]  # what was chosen before it was renamed is kept
        self.assertEqual(window.actions.folders(tide), [])
        window.actions.former_names.clear()

    def test_a_clone_chosen_with_the_mouse(self):
        """GTK still uses the list that was clicked: it must not be destroyed yet. The tests stop at its complaints."""
        self.history(1, 10)
        self.clone("lantern", "paper-lantern")
        backup = self.clone("backup/lantern", "paper-lantern")
        window, preferences = self.open_preferences()
        [paper] = window.repositories
        wait(lambda: len(window.actions.found(paper)) == 2 and preferences.found.get_child_at(2, 0).get_text())

        def entries():  # nothing here must keep the list itself, which would hide the defect
            choice = preferences.found.get_child_at(1, 0)
            choice.popup()
            settle(0.05)
            menu = next(menu for menu in Gtk.Menu.get_for_attach_widget(choice) if menu.get_children())
            return menu.get_children()

        entries()[1].activate()
        wait(lambda: preferences.found.get_child_at(1, 0).get_active_text() == words.path(backup))
        settle()
        self.assertEqual(window.actions.folders(paper)[0], backup)

    def test_a_chosen_clone_that_is_not_there(self):  # Q2
        """Another one is not used in its place without a word: it may be an old copy."""
        self.history(2, 10)
        used, copy = self.clone("disk/lantern", "paper-lantern"), self.clone("lantern", "paper-lantern")
        self.settings["clones"] = {"octo/paper-lantern": used}
        window, preferences = self.open_preferences()
        paper = next(r for r in window.repositories if r.short == "paper-lantern")
        row = window.repositories.index(paper)
        wait(lambda: window.actions.folders(paper) == [used, copy])
        window.list.select(paper.id)
        for away in (True, False):
            os.rename(*(used, f"{used}-away")[:: 1 if away else -1])
            preferences.search_again.clicked()
            wait(preferences.search_again.get_sensitive)
            self.assertEqual(window.actions.folders(paper), [] if away else [used, copy])
            choice = preferences.found.get_child_at(1, row)
            said = "Not there: ~/disk/lantern" if away else "~/disk/lantern"
            self.assertEqual(choice.get_active_text(), said)
            self.assertEqual("~/disk/lantern is not there" in window.panel.clone_text.get_text(), away)
        preferences.found.get_child_at(1, row).set_active_id(copy)
        self.assertEqual(window.actions.folders(paper), [copy, used])

    def test_a_name_that_is_used_again(self):
        """The clones with this name, and what was chosen for it, are those of the new repository."""
        self.history(1, 10)
        old, new = self.clone("old", "big-lantern"), self.clone("new", "paper-lantern")
        with contextlib.closing(open_history()) as store, store.writing():
            known = store.repository(1)
            facts = {key: known[key] for key in ("github_id", "node_id", "created", "permission")}
            store.save_repository({**facts, "name": "octo/big-lantern"})
        window, _preferences = self.open_preferences()
        wait(lambda: window.actions.clones)
        self.assertEqual(window.actions.folders(window.repositories[0]), [old, new])  # GitHub still leads to it
        with contextlib.closing(open_history()) as store, store.writing():
            store.save_repository({**facts, "github_id": 77, "node_id": "R_77", "name": "octo/paper-lantern"})
        window.reload()
        self.assertEqual({r.short: window.actions.folders(r) for r in window.repositories}, {
            "big-lantern": [old], "paper-lantern": [new]})  # fmt: skip

    def test_folders_to_search(self):
        """One that is added does not take the place of the home folder, and the last one cannot be removed."""
        self.history(1, 10)
        window, preferences = self.open_preferences()
        elsewhere = self.clone("snap/disk/lantern", "paper-lantern")  # where the search does not go by itself
        self.replace(preferences, "_choose_folder", lambda *_: str(self.folder / "snap" / "disk"))

        def shown():
            return [text.get_text() for text in every(preferences.folders, Gtk.Label) if text.get_text() != "Remove"]

        self.assertEqual(shown(), ["Your home folder"])
        find_button(preferences, "Add a folder…").clicked()
        self.assertEqual(shown(), ["Your home folder", "~/snap/disk"])
        self.assertEqual(config.load()["folders"], [str(self.folder), str(self.folder / "snap" / "disk")])
        wait(lambda: window.actions.found(window.repositories[0]) == [elsewhere])
        find_button(preferences, "Remove").clicked()
        self.assertEqual(shown(), ["~/snap/disk"])
        self.assertEqual(every(preferences.folders, Gtk.Button), [])


class About(Windows):
    def test_states(self):
        self.history(1, 30)
        new = update.Outcome("Version 9.0.0 is available", "You have 0.9.1.", "- Something new.", "install")
        self.replace(update, "check", lambda: new)
        self.replace(update, "install", lambda: update.Outcome("Update installed", "Restart to use it.", "", "restart"))
        window = self.open()
        window.show_about()
        dialog = dialogs()[-1]
        self.assertIsInstance(dialog, about.AboutDialog)
        wait(dialog.actions["install"].get_visible)
        self.picture(dialog, "about-available")
        dialog.actions["install"].grab_focus()
        dialog.actions["install"].clicked()
        wait(dialog.actions["restart"].get_visible)
        self.assertIs(dialog.get_focus(), dialog.actions["restart"], "the other one has gone away with the keyboard")
        dialog.actions["restart"].clicked()
        self.assertTrue(APPLICATION.restart)


if __name__ == "__main__":
    unittest.main()
