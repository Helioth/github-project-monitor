"""The main window."""

import contextlib
import sqlite3
import sys
from datetime import datetime, timezone

from . import ID, NAME, PAGE, clones, config, figures, notify, running, schedule, update, words
from .about import AboutDialog
from .actions import Actions
from .appearance import Appearance
from .attention_view import AttentionList
from .first_run import FirstRun
from .gtk import Gdk, Gio, GLib, Gtk
from .listing import RepositoryList
from .panel import Panel
from .preferences import Preferences
from .store import TooRecent, open_history
from .widgets import ICON, box, button, compact_lists, in_background, label, menu, open_page, say

HELP = f"{PAGE}/blob/main/docs/how-it-works.md"
STALE = 20  # hours after which the figures are collected again, without being asked
NO_DAILY = "The figures are collected only while this window is open. GitHub forgets them after 14 days."


class Window(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title=NAME)
        self.set_default_size(1100, 720)
        self.settings = config.load()
        self.settings["columns"] = [key for key in self.settings["columns"] if key in figures.METRICS]
        if self.settings["period"] not in figures.PERIODS:
            self.settings["period"] = config.DEFAULTS["period"]
        application.show_theme(self.settings["theme"])
        self.actions = Actions(self, self.settings)
        self.collector, self.following, self.preferences = None, False, None
        self.repositories, self.selected, self.scheduled = [], None, None
        try:
            self.store = open_history()
        except (TooRecent, sqlite3.Error, OSError) as error:
            self.store = None
            self.add(label(f"The history cannot be opened.\n\n{error}", wrap=True, selectable=True, margin=30))
            self.show_all()
            return
        self.connect("destroy", lambda *_: self.store.close())
        if self.store.last_success():
            self.settings["ready"] = True
        self._build()
        self._make_shortcuts()
        if self.settings["ready"]:
            self._show_content()
        else:
            self.page = FirstRun(self.store, self.settings, self._first_run_finished)
            self.stack.add_named(self.page, "first run")
            self.page.show_all()
            self.stack.set_visible_child_name("first run")
            self.toolbar.hide()
        self._watch_collections()
        GLib.timeout_add_seconds(60, self._each_minute)
        self.show()

    # ------------------------------------------------------------------------ building

    def _build(self):
        self.toolbar = self._make_toolbar()
        self.messages = Gtk.InfoBar(no_show_all=True)
        self.message = label(wrap=True, selectable=True, can_focus=False, max_width_chars=200)
        self.message.show()
        self.messages.get_content_area().add(self.message)
        self.messages.connect("response", self._message_answered)
        self.attention = AttentionList(self._open_item, self._set_done)
        self.list = RepositoryList(self._select, self._menu_of)
        self.panel = Panel(self.store, self.actions)
        self.paned = Gtk.Paned()
        self.paned.pack1(self.list, resize=False, shrink=False)
        self.paned.pack2(self.panel, resize=True, shrink=False)
        content = box(self.attention, vertical=True, spacing=8)
        content.pack_start(self.paned, True, True, 0)
        self.stack = Gtk.Stack()
        self.stack.add_named(content, "content")
        self.stack.add_named(
            box(
                label("No repository is followed.", halign=Gtk.Align.CENTER),
                button("Choose the repositories…", clicked=self.show_preferences, halign=Gtk.Align.CENTER),
                vertical=True, spacing=12, valign=Gtk.Align.CENTER,
            ),
            "nothing",
        )  # fmt: skip
        page = box(self.toolbar, self.messages, vertical=True, spacing=6)
        page.pack_start(self.stack, True, True, 0)
        self.add(page)
        page.show_all()

    def _make_toolbar(self):
        self.search = Gtk.SearchEntry(placeholder_text="Search repositories", width_chars=22)
        self.search.connect("search-changed", lambda entry: self.list.search(entry.get_text()))
        periods = box(spacing=0)
        periods.get_style_context().add_class("linked")
        self.periods, group = {}, None
        for period, name in figures.PERIODS.items():
            choice = Gtk.RadioButton(group=group, label=name, draw_indicator=False)
            group = group or choice
            choice.set_active(period == self.settings["period"])
            choice.connect("toggled", self._period_chosen, period)
            self.periods[period] = choice
            periods.pack_start(choice, False, False, 0)
        self.failures = button(clicked=self._show_failures, flat=True, no_show_all=True)
        self.updated, self.spinner = label(dim=True), Gtk.Spinner(no_show_all=True)
        self.refresh = button(icon="view-refresh-symbolic", help="Collect now (F5)", clicked=self.collect)
        self.menu = menu(
            ("Preferences", self.show_preferences), ("Help", lambda: open_page(self, HELP)), ("About", self.show_about)
        )
        self.menu.set_halign(Gtk.Align.END)
        toolbar = box(self.search, periods, spacing=8, margin=8, margin_bottom=0)
        for widget in (
            Gtk.MenuButton(label="Menu", popup=self.menu),
            self.refresh,
            self.updated,
            self.spinner,
            self.failures,
        ):
            toolbar.pack_end(widget, False, False, 0)
        return toolbar

    def _make_shortcuts(self):
        keys = Gtk.AccelGroup()
        self.add_accel_group(keys)
        for key, action in {
            "F5": self.collect, "F1": lambda: open_page(self, HELP), "<Control>q": self.destroy,
            "<Control>f": self.search.grab_focus, "<Control>comma": self.show_preferences,
        }.items():  # fmt: skip
            keys.connect(
                *Gtk.accelerator_parse(key), Gtk.AccelFlags.VISIBLE, lambda *_, action=action: action() or True
            )

    # ------------------------------------------------------------------------ content

    def _first_run_finished(self):
        self.settings["ready"] = True
        config.save(self.settings)
        self.toolbar.show()
        self._show_content()
        self.stack.get_child_by_name("first run").destroy()

    def _show_content(self):
        self.actions.clones = clones.remembered()
        self.notes = self.store.take_notes()
        self.reload()
        self.list.view.grab_focus()
        self.find_clones()
        in_background(self, schedule.state, self._schedule_read)
        in_background(self, update.replace_entry_of_2_0, lambda _: None)
        self._collect_if_stale()

    def reload(self):
        """Reads the history again. The selection and the position are kept."""
        self.repositories = figures.load(self.store, self.settings)
        self.today = datetime.now(timezone.utc).date()
        names = {}
        for row in self.store.rows("SELECT * FROM names"):
            names.setdefault(row["repository"], []).append(row["name"])
        self.actions.former_names = names
        self._show_list()
        self._show_attention()
        self._show_state()

    def _show_list(self):
        self.list.show_repositories(self.repositories, self.settings["columns"], self.settings["period"], self.today)
        self.stack.set_visible_child_name("content" if self.repositories else "nothing")
        self._show_selected()

    def _select(self, number):
        self.selected = number
        self._show_selected()

    def _show_selected(self):
        available = [r for r in self.repositories if not r.row["gone"]]
        chosen = [r for r in self.repositories if r.id == self.selected]
        shown, title = (chosen, None) if chosen else (available, "All repositories")
        self.panel.set_visible(bool(shown))
        if shown:
            self.panel.show_repositories(shown, title, self.settings["period"], self.today)

    def _period_chosen(self, choice, period):
        if choice.get_active():
            self.settings["period"] = period
            config.save(self.settings)
            self._show_list()

    def _menu_of(self, repository):
        hide = "Hide", lambda: self._hide(repository)
        return menu(*self.actions.pages(repository), None, *self.actions.terminal(repository), hide)

    def _hide(self, repository):
        self.store.choose(repository.id, False)
        self.reload()

    # ------------------------------------------------------------------------ attention

    def _show_attention(self):
        followed = {repository.id for repository in self.repositories if not repository.row["gone"]}
        items = notify.visible(self.store.attention(), followed)
        self.attention.show_items(items)
        news = notify.news(items)
        if news:
            with contextlib.suppress(sqlite3.OperationalError):
                self.store.mark("notified", news)  # seen here: the next collection does not repeat it
        self.set_title(f"({len(items)}) {NAME}" if items else NAME)

    def _open_item(self, item):
        open_page(self, item["url"])

    def _set_done(self, item):
        try:
            self.store.mark("done", [item])
        except sqlite3.OperationalError as error:
            say(self, "It could not be set aside", str(error))
        self._show_attention()

    # ------------------------------------------------------------------------ collections

    def _watch_collections(self):
        """A collection may also be started by the timer."""
        config.make_folder(config.state_folder())
        self.monitor = Gio.File.new_for_path(str(running.progress_file())).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", lambda *_: self._follow())
        self._follow()

    def collect(self):
        """Starts a collection in a process of its own: it goes on even if the window is closed."""
        if self.following or not self.settings["ready"]:
            return
        command = [sys.executable, str(config.PROGRAM / "collector.py"), "--once", "--no-notification"]
        self.collector = Gio.Subprocess.new(
            command, Gio.SubprocessFlags.STDERR_PIPE | Gio.SubprocessFlags.STDOUT_SILENCE
        )
        self.collector.communicate_utf8_async(None, None, self._collected)
        self._follow()

    def _collected(self, process, result):
        _, _, errors = process.communicate_utf8_finish(result)
        self.collector = None
        if not process.get_successful() and not self.store.last_run():
            say(self, "The collection failed", errors)

    def _follow(self):
        if not self.following and self.settings["ready"] and (self.collector or running.progress()):
            self.following = True
            self.refresh.set_sensitive(False)
            self.spinner.show()
            self.spinner.start()
            GLib.timeout_add(300, self._show_progress)

    def _show_progress(self):
        progress = running.progress()
        if progress or self.collector:
            text = "Looking at GitHub…"
            if progress and progress["total"]:
                text = f"Reading {progress['name']} ({progress['done'] + 1} of {progress['total']})…"
            self.updated.set_text(text)
            return GLib.SOURCE_CONTINUE
        self.following = False
        self.spinner.stop()
        self.spinner.hide()
        self.refresh.set_sensitive(True)
        self.reload()
        return GLib.SOURCE_REMOVE

    def _collect_if_stale(self):
        last = self.store.last_success()
        run = self.store.last_run()
        hours = (datetime.now(timezone.utc) - words.parse(last)).total_seconds() / 3600 if last else STALE
        tried = (datetime.now(timezone.utc) - words.parse(run["finished"])).total_seconds() / 3600 if run else 1
        if hours >= STALE and tried >= 1:
            self.collect()

    def _each_minute(self):
        if self.settings["ready"] and self.get_visible() and not self.following:
            self._show_updated()
            self._collect_if_stale()
        return GLib.SOURCE_CONTINUE

    # ------------------------------------------------------------------------ state and messages

    def _show_state(self):
        self._show_updated()
        failures = self.last_failures()
        count = len({row["name"] for row in failures})
        self.failures.set_visible(bool(count))
        self.failures.set_label(f"{count} incomplete")
        self.failures.set_tooltip_text(
            f"{words.plural(count, 'repository', 'repositories')} could not be read completely. Click for the reasons."
        )
        self._show_message()

    def _show_updated(self):
        last = self.store.last_success()
        self.updated.set_text(f"Updated {words.ago(last)}" if last else "Nothing collected yet")
        health = figures.health(self.repositories, self.today)
        self.updated.set_tooltip_text(f"Last collection: {words.moment(last)}\n{health}" if last else health)

    def last_failures(self):
        return self.store.rows("SELECT * FROM failures WHERE run = (SELECT max(id) FROM runs)")

    def _show_failures(self):
        lines = [f"{row['name']}, {row['what']}: {row['reason']}" for row in self.last_failures()[:20]]
        text = "The known figures were kept. The rest will be asked again at the next collection."
        say(self, "Some figures could not be read", "\n".join([*lines, "", text]))

    def _schedule_read(self, state):
        self.scheduled = state if isinstance(state, schedule.State) else None
        self._show_message()

    def _show_message(self):
        """One message at a time, the most important first; nothing if everything is fine."""
        run, left = self.store.last_run(), figures.days_left(self.store.last_success(), self.today)
        actions = []
        if self.notes:
            text, kind, actions = "\n".join(self.notes), Gtk.MessageType.INFO, [("OK", self._forget_notes)]
        elif run and run["problem"]:
            text, kind = f"The last collection stopped. {run['problem']}", Gtk.MessageType.WARNING
            actions = (
                [("Preferences", self.show_preferences)] if "sign" in run["problem"] else [("Try again", self.collect)]
            )
        elif left is not None:
            text = "Nothing was collected for a while. "
            text += f"In {words.plural(left, 'day')}, figures will be lost." if left else "Figures are being lost."
            kind, actions = Gtk.MessageType.WARNING, [("Collect now", self.collect)]
        elif self.scheduled and self.scheduled.mechanism and not self.scheduled.time and self.settings["remind_daily"]:
            text, kind = NO_DAILY, Gtk.MessageType.INFO
            actions = [("Collect every day", self._enable_daily), ("Not now", self._forget_daily)]
        else:
            self.messages.hide()
            return
        self.message.set_text(text)
        self.messages.set_message_type(kind)
        for child in self.messages.get_action_area().get_children():
            child.destroy()
        self.answers = [action for _, action in actions]
        for number, (name, _) in enumerate(actions):
            self.messages.add_button(name, number)
        self.messages.show()

    def _message_answered(self, _bar, number):
        if 0 <= number < len(self.answers):
            self.messages.hide()
            self.answers[number]()

    def _forget_notes(self):
        self.notes = []
        self._show_message()

    def _forget_daily(self):
        self.settings["remind_daily"] = False
        self.settings_changed("remind_daily")

    def _enable_daily(self):
        try:
            schedule.enable()
        except schedule.Impossible as reason:
            say(self, "The daily collection could not be set up", str(reason))
        in_background(self, schedule.state, self._schedule_read)

    # ------------------------------------------------------------------------ clones, preferences, about

    def find_clones(self):
        """Looks for the local clones in the background."""

        def found(result):
            if isinstance(result, dict):
                clones.remember(result)
                self.actions.clones = result
                if self.repositories:
                    self.panel.show_clone()
            if self.preferences:
                self.preferences.show_clones()

        folders = list(self.settings["folders"])
        in_background(self, lambda: clones.find(folders), found)

    def settings_changed(self, key):
        """Called after each change in the preferences: it is saved and applied at once."""
        config.save(self.settings)
        if key == "theme":
            self.get_application().show_theme(self.settings["theme"])
        elif key == "folders":
            self.find_clones()
        elif key in ("clones", "editor", "editor_command", "terminal", "terminal_command"):
            if self.repositories:
                self.panel.show_clone()
        elif key == "daily":
            in_background(self, schedule.state, self._schedule_read)
        elif key == "columns":
            self._show_list()
        elif key in ("repositories", "accounts", "private", "forks", "archived"):
            self.reload()

    def show_preferences(self):
        if self.preferences:
            self.preferences.present()
            return
        self.preferences = Preferences(self)

        def closed(*_):
            self.preferences = None

        self.preferences.connect("destroy", closed)

    def show_about(self):
        AboutDialog(self, self.restart)

    def restart(self):
        self.get_application().restart = True
        self.destroy()


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        GLib.set_application_name(NAME)
        GLib.set_prgname(ID)  # the desktop recognises the window by this name and by that of its class
        Gdk.set_program_class(ID)
        self.restart = False
        self.window = None
        self.appearance = None

    def show_theme(self, choice):
        if self.appearance:
            self.appearance.apply(choice)
        else:
            self.appearance = Appearance(choice)

    def do_activate(self):
        if not self.window:
            with contextlib.suppress(GLib.Error):  # a system that cannot read SVG pictures
                Gtk.Window.set_default_icon_from_file(str(ICON))
            compact_lists()
            self.window = Window(self)
        self.window.present_with_time(Gdk.CURRENT_TIME)
