"""The real window, with an invented GitHub. Needs a display and dbus-run-session: see run_tests.sh.

PICTURES=folder keeps a picture of what each test shows.
"""

import contextlib
import io
import itertools
import os
import shutil
import sqlite3
import sys
import time
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

import invented
from fake_github import FakeGitHub, release
from helpers import ROOT, TestCase

from gpm import (
    about,
    actions,
    choices,
    clones,
    config,
    exchange,
    figures,
    first_run,
    github,
    launch,
    notify,
    opening,
    running,
    schedule,
    update,
    widgets,
    words,
)
from gpm import window as module
from gpm.appearance import KEY, PORTAL, READER, is_dark
from gpm.gtk import Gdk, Gio, GLib, Gtk
from gpm.listing import EVERYTHING
from gpm.opening import open_history
from gpm.preferences import Preferences
from gpm.store import stamp, utc_now

BUS = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")  # optional: without it, the desktop cannot be followed
APPLICATION = module.Application()
APPLICATION.register(None)
PICTURES = os.environ.get("PICTURES")
PORTAL_INTERFACE = f"""<node><interface name="{READER}">
<method name="Read"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<signal name="SettingChanged"><arg type="s"/><arg type="s"/><arg type="v"/></signal></interface></node>"""


class Desktop:
    """A desktop that asks for a dark appearance, then for what the tests decide."""

    DARK, LIGHT = 1, 2

    def __init__(self):
        self.scheme = self.DARK
        self.connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        interface = Gio.DBusNodeInfo.new_for_xml(PORTAL_INTERFACE).interfaces[0]
        self.connection.register_object(PORTAL[1], interface, self._answer, None, None)
        Gio.bus_own_name_on_connection(self.connection, PORTAL[0], 0, None, None)

    def _answer(self, _connection, _sender, _path, _interface, _method, _parameters, invocation):
        invocation.return_value(GLib.Variant("(v)", (GLib.Variant("v", GLib.Variant("u", self.scheme)),)))

    def ask_for(self, scheme):
        self.scheme = scheme
        change = GLib.Variant("(ssv)", (*KEY, GLib.Variant("u", scheme)))
        self.connection.emit_signal(None, PORTAL[1], READER, "SettingChanged", change)
        wait(lambda: APPLICATION.appearance.desktop == scheme)


def wait(condition, limit=20):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "nothing happens any more"
        Gtk.main_iteration_do(False) or time.sleep(0.002)


def settle(seconds=0.15):
    end = time.monotonic() + seconds
    wait(lambda: time.monotonic() > end)


def every(widget, kind):
    """All the widgets of a kind inside another one."""
    found = [widget] if isinstance(widget, kind) else []
    children = widget.get_children() if isinstance(widget, Gtk.Container) else []
    return found + [one for child in children for one in every(child, kind)]


def find_button(widget, text):
    return next(
        b for b in every(widget, Gtk.Button) if b.get_visible() and text in (b.get_label(), b.get_tooltip_text())
    )


def dialogs():
    return [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.Dialog) and w.get_visible()]


DESKTOP = Desktop() if BUS else None


def setUpModule():
    """The desktop is dark when the program starts: this is read, then followed."""
    APPLICATION.show_theme("system")
    if DESKTOP:
        wait(lambda: APPLICATION.appearance.desktop == DESKTOP.DARK)
        DESKTOP.ask_for(DESKTOP.LIGHT)


class Windows(TestCase):
    def setUp(self):
        super().setUp()
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = BUS or os.environ["DBUS_SESSION_BUS_ADDRESS"]
        self.replace(config, "PROGRAM", ROOT)
        self.fake = FakeGitHub(now=stamp(utc_now()))
        self.addCleanup(self.fake.close)
        os.environ["GPM_GITHUB_API"] = self.fake.address
        self.replace(github, "API", self.fake.address)
        self.replace(sys, "excepthook", lambda *error: (errors.append(error), sys.__excepthook__(*error)))
        errors = []  # those of the callbacks, which GTK does not pass on
        self.addCleanup(lambda: self.assertEqual(errors, []))
        self.opened = []
        for owner in (module, actions, widgets):
            self.replace(owner, "open_page", lambda _widget, address: self.opened.append(address))
        self.settings = config.load()
        self.settings.update(ready=True, remind_daily=False)

    def history(self, *arguments, **options):
        store = open_history()
        invented.fill(store, *arguments, **options)
        store.close()

    def open(self, width=1100, height=720):
        config.save(self.settings)
        APPLICATION.restart, APPLICATION.window = False, None
        APPLICATION.activate()
        window = APPLICATION.window
        self.addCleanup(lambda: window.destroy() if window.get_window() else None)
        window.resize(width, height)
        wait(window.get_mapped)
        settle()
        return window

    def picture(self, widget, name):
        settle()
        if PICTURES:
            surface = widget.get_window()
            pixels = Gdk.pixbuf_get_from_window(surface, 0, 0, surface.get_width(), surface.get_height())
            pixels.savev(str(Path(PICTURES, f"{name}.png")), "png", [], [])

    def said(self):
        """The last message, which is closed."""
        wait(lambda: any(isinstance(dialog, Gtk.MessageDialog) for dialog in dialogs()))
        dialog = next(dialog for dialog in dialogs() if isinstance(dialog, Gtk.MessageDialog))
        text = f"{dialog.props.text}\n{dialog.props.secondary_text}"
        dialog.response(Gtk.ResponseType.CLOSE)
        settle(0.02)
        return text


class FirstStart(Windows):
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
        page.sign_in.again.clicked()
        wait(lambda: "Signed in as octo" in page.sign_in.state.get_text())
        ticked = {row[2]: row[1] for row in page.choice.model}
        self.assertEqual(ticked, {"octo/tool": True, "octo/secret": False, "octo/copy": False, "octo/second": True})
        page.choice._toggled(next(row for row in page.choice.model if row[2] == "octo/second"))
        self.assertTrue(page.start.get_sensitive())
        self.picture(window, "first-2-signed-in")

        wait(lambda: "systemd" in page.daily_note.get_text())
        page.start.clicked()
        self.assertEqual(schedule.state().time, schedule.DEFAULT_TIME)
        wait(lambda: window.repositories and window.repositories[0].series["views"] and not window.following)
        self.assertEqual([r.name for r in window.repositories], ["octo/tool"])
        self.assertIn("42", window.panel.tiles["views"].value.get_text())
        self.assertIn("7", window.panel.tiles["stars"].value.get_text())
        self.picture(window, "first-3-figures")
        self.assertTrue(config.load()["ready"])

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
        wait(lambda: [row[2] for row in page.choice.model] == ["octo-guild/shared"])
        page.other.entry.set_text("https://github.com/someone/great-tool/issues/3")
        page.other.button.clicked()
        wait(lambda: len(page.choice.model) == 2)
        self.assertEqual([row[1] for row in page.choice.model], [True, True])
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
        wait(lambda: "at 06:40. Another copy of the program already does it" in page.daily_note.get_text())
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


class Main(Windows):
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
        for column in window.list.view.get_columns():
            column.clicked()
            self.assertEqual(window.list.sorted[0][0].number, EVERYTHING)
            column.clicked()
            self.assertEqual(window.list.sorted[0][0].number, EVERYTHING)
        self.settings_of(window, columns=["clones"])
        self.assertEqual(len(window.list.view.get_columns()), 2)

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
        columns = sum(column.get_width() for column in window.list.view.get_columns())
        self.assertLessEqual(columns, window.list.view.get_allocated_width())
        self.picture(window, "main-pointed")

    def test_small_window_and_long_names(self):
        self.replace(launch, "editors", lambda: [])  # its button is then the longest
        self.history(40, 60, long_names=True)
        window = self.open(900, 600)
        self.assertLessEqual(window.get_preferred_width()[0], 900)
        window.list.select(2)
        settle()
        self.assertEqual(window.get_size(), (900, 600))
        self.picture(window, "main-long-names")

    def test_attention(self):
        self.history(9, 30)
        window = self.open()
        items = list(window.attention.items)
        self.assertIn("(4)", window.get_title())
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
        grid.get_child_at(4, 0).clicked()
        self.assertIn("Nothing needs your attention", window.attention.title.get_text())

    def test_more_figures(self):
        self.history(2, 60)
        window = self.open()
        panel = window.panel
        self.assertEqual(panel.more.title.get_text(), "More ▾")
        next(item for item in panel.others.get_children() if item.get_label() == "Open issues").activate()
        self.assertEqual((panel.metric, panel.more.title.get_text()), ("issues", "Open issues ▾"))
        self.assertTrue(panel.more.get_active())
        self.assertEqual(panel.title.get_text(), "Open issues")
        self.assertIn(panel.more.value.get_text(), "4")
        self.picture(window, "main-more")
        panel.tiles["stars"].clicked()
        self.assertEqual((panel.metric, panel.more.title.get_text()), ("stars", "More ▾"))
        self.assertEqual(panel.more.note.get_text(), "6 others")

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
            self.assertRegex(tile.note.get_text(), r"^1 of 2 repositories before \d+ \w+$")
            self.assertIn(
                "Not compared with the 30 days before: not enough is known of tide-clock", tile.get_tooltip_text()
            )
            self.picture(window, f"main-no-percentage-{theme}-{size[0]}")
            window.destroy()

    def test_search_without_result(self):
        self.history(2, 30)
        window = self.open()
        self.assertFalse(window.list.nothing.get_visible())
        window.search.set_text("<zeppelin>")
        wait(window.list.nothing.get_visible)
        self.assertEqual(window.list.nothing.get_text(), "No repository has “<zeppelin>” in its name.")
        self.picture(window, "main-search-nothing")
        window.search.set_text("tide")
        wait(lambda: not window.list.nothing.get_visible())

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
        self.assertEqual(panel.dates["referrer"].get_text(), f"14 days before {words.day(today - timedelta(days=60))}")
        self.picture(window, "main-old-origins")

    def test_repository_of_someone_else(self):
        self.history(1, 60)
        store = open_history()
        store.connection.execute("UPDATE repositories SET permission = 'READ', no_traffic = 'its maintainers only'")
        for table in ("traffic", "events", "attention", "sources"):
            store.connection.execute(f"DELETE FROM {table}")
        store.connection.commit()
        store.close()
        window = self.open()
        self.assertNotIn("yet", window.panel.tiles["views"].note.get_text())
        text = window.panel.activity.get_child_at(0, 0).get_text()
        self.assertEqual(text, "It is read in the repositories that you maintain only")
        self.picture(window, "main-not-mine")

    def test_collection_keeps_the_selection_and_the_order(self):
        os.environ["GH_TOKEN"] = "invented"
        for name in ("octo/b", "octo/a", "octo/c"):
            self.fake.add(name, views={self.fake.day(1): (30, 9)})
        window = self.open()  # nothing is known: it collects without being asked
        wait(lambda: len(window.repositories) == 3 and not window.following)
        chosen = window.repositories[2].id
        window.list.sorted.set_sort_column_id(0, Gtk.SortType.DESCENDING)
        window.list.select(chosen)
        self.fake.repositories["octo/a"]["views"][self.fake.day(1)] = (50, 9)
        self.fake.delay = 0.05
        window.refresh.clicked()
        self.assertTrue(window.following)
        self.assertFalse(window.refresh.get_sensitive())
        wait(lambda: " of 3)" in window.updated.get_text())
        self.picture(window, "main-collecting")
        wait(lambda: not window.following)
        self.assertEqual((window.list.current(), window.selected), (chosen, chosen))
        self.assertEqual([row[0].title for row in window.list.sorted], ["All repositories", "c", "b", "a"])
        self.assertEqual(sum(sum(r.series["views"].values()) for r in window.repositories), 110)

    def test_collection_of_the_timer_is_followed(self):
        self.history(2, 30)
        window = self.open()
        with running.collection():
            running.report(0, 2, "octo/tool")
            wait(lambda: window.following)
            wait(lambda: "(1 of 2)" in window.updated.get_text())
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

    def test_right_click_and_hide(self):
        self.history(3, 30)
        window = self.open()
        repository = window.repositories[1]
        menu = window.list.menu_of(repository)
        entries = menu.get_children()
        entries[1].activate()
        self.assertEqual(self.opened, [f"https://github.com/{repository.name}/issues"])
        entries[-1].activate()
        self.assertEqual(len(window.repositories), 2)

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
        panel.pull.clicked()
        wait(lambda: pulled == [folder])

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

    def test_settings_written_by_hand(self):
        self.history(2, 30)
        self.settings.update(period="soon", columns=["views", "fame"], theme="pink", editor="ed", terminal="none")
        window = self.open()
        self.assertEqual(len(window.list.view.get_columns()), 2)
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
        self.assertNotIn("settings", window.message.get_text())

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
        self.assertEqual(window.stack.get_visible_child_name(), "nothing")
        self.picture(window, "main-nothing")


class Damaged(Windows):
    """Whatever the state of the files, there is a window, it says what is wrong, and its menu can be used."""

    def check_that_the_menu_works(self, window):
        self.assertEqual(window.stack.get_visible_child_name(), "problem")
        self.assertFalse(window.tools.get_visible())
        self.assertFalse(window.problem.get_can_focus())  # else its text would be selected
        preferences, help_page, about_dialog = window.menu.get_children()
        preferences.activate()
        book = window.preferences.book
        titles = [book.get_tab_label_text(page) for page in book.get_children()]
        self.assertEqual(titles, ["Collection", "Notifications", "Appearance", "Tools"])
        wait(window.preferences.daily.get_sensitive)
        window.preferences.daily.set_active(True)
        wait(lambda: schedule.state().time)
        settle()
        window.preferences.destroy()
        help_page.activate()
        self.assertEqual(self.opened, [module.HELP])
        self.replace(update, "check", lambda: update.Outcome("Up to date", "", "", ""))
        about_dialog.activate()
        dialogs()[-1].destroy()
        window.collect()  # F5
        window._each_minute()
        self.assertFalse(window.following)

    def test_history_from_a_later_version(self):
        self.history(1, 3)
        store = open_history()
        version = store.value("PRAGMA user_version")
        store.connection.execute("PRAGMA user_version = 99")
        store.close()
        window = self.open()
        self.assertIn("later version", window.problem.get_text())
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


class Themes(Windows):
    def test_choice(self):
        self.history(1, 30)
        window = self.open()
        for theme in ("dark", "light"):
            window.settings["theme"] = theme
            window.settings_changed("theme")
            settle(0.05)
            self.assertIs(is_dark(window), theme == "dark")

    @unittest.skipUnless(DESKTOP, "there is no bus")
    def test_follows_the_desktop_while_running(self):
        self.history(3, 60)
        window = self.open()
        DESKTOP.ask_for(DESKTOP.DARK)
        self.assertTrue(is_dark(window))
        self.picture(window, "theme-dark")
        DESKTOP.ask_for(DESKTOP.LIGHT)
        self.assertFalse(is_dark(window))
        self.picture(window, "theme-light")


class PreferencesTabs(Windows):
    def open_preferences(self, **options):
        os.environ["GH_TOKEN"] = "invented"
        window = self.open(**options)
        window.show_preferences()
        self.addCleanup(lambda: window.preferences and window.preferences.destroy())
        return window, window.preferences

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
        preferences.time.set_active_id("21:00")
        wait(lambda: schedule.state().time == "21:00")
        wait(lambda: "21:00" in preferences.mechanism.get_text())

        preferences.columns["downloads"].set_active(False)
        preferences.columns["forks"].set_active(True)
        self.assertEqual(config.load()["columns"], ["views", "stars", "forks"])
        self.assertEqual(window.list.columns, ["views", "stars", "forks"])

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
        with window.store.writing():
            window.store.connection.execute("DELETE FROM traffic WHERE day > (SELECT min(day) FROM traffic)")
        self.replace(preferences, "_agree", lambda *_: True)
        preferences.import_file(file)
        self.assertIn("was imported", self.said())
        self.assertGreater(len(window.repositories[0].series["views"]), 35)
        name = window.repositories[0].name
        preferences.forgotten.set_active_id(str(window.repositories[0].id))
        preferences.forget.clicked()
        self.assertNotIn(name, [r.name for r in window.repositories])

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


class About(Windows):
    def test_states(self):
        self.history(1, 30)
        new = update.Outcome("Version 9.0.0 is available", "You have 3.0.0.", "- Something new.", "install")
        self.replace(update, "check", lambda: new)
        self.replace(update, "install", lambda: update.Outcome("Update installed", "Restart to use it.", "", "restart"))
        window = self.open()
        window.show_about()
        dialog = dialogs()[-1]
        self.assertIsInstance(dialog, about.AboutDialog)
        wait(dialog.actions["install"].get_visible)
        self.picture(dialog, "about-available")
        dialog.actions["install"].clicked()
        wait(dialog.actions["restart"].get_visible)
        dialog.actions["restart"].clicked()
        self.assertTrue(APPLICATION.restart)


if __name__ == "__main__":
    unittest.main()
