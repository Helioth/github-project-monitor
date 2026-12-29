"""The main window."""

import contextlib
import copy
import math
import sqlite3
import sys
import time
import traceback
from datetime import datetime, timezone

from . import ID, NAME, PAGE, VERSION, clones, config, figures, notify, running, schedule, update, words
from .about import AboutDialog
from .actions import Actions
from .appearance import Appearance
from .attention_view import AttentionList
from .first_run import FirstRun
from .gtk import Gdk, Gio, GLib, Gtk
from .help_view import HelpWindow
from .listing import RepositoryList
from .opening import open_history
from .panel import Panel
from .places import SOON, Place, keep, screen
from .preferences import Preferences
from .store import TooRecent, is_damaged
from .widgets import (
    ICON,
    Progress,
    Split,
    add_style,
    box,
    button,
    in_background,
    keep_keyboard,
    label,
    menu,
    open_on_github,
    open_page,
    say,
    tell_ages,
)

TITLE = f"{NAME} {VERSION}"
STALE = 20  # hours after which the figures are collected again, without being asked
PATIENCE = 1  # hours before trying again after a failure
INTERRUPTED = "It was interrupted."
SLOW = 8  # seconds without an answer before saying that GitHub is waited for
FIRST = "The first collection also reads the past of your repositories. It takes longer this time only."
USUAL = 1100, 720  # pixels
LIMIT = "GitHub limits what it does for an account in a minute. The rest is read as soon as it allows it."
NO_DAILY = "The figures are collected only while this window is open. GitHub forgets them after 14 days."


class Window(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title=TITLE)
        self.notes = list(filter(None, [config.set_aside_if_damaged()]))
        self.settings = config.load()
        self.settings["columns"] = [key for key in figures.METRICS if key in self.settings["columns"]]
        if self.settings["period"] not in figures.PERIODS:
            self.settings["period"] = config.DEFAULTS["period"]
        application.show_theme(self.settings["theme"])
        self.actions = Actions(self, self.settings)
        self.store, self.today = None, datetime.now(timezone.utc).date()
        self.collector, self.following, self.first = None, False, False
        self.preferences = self.help = None  # their windows, while they are open
        self.tried = None  # when this window last started a collection
        self.again = False  # whether another one must follow it
        self.searches = 0  # how many times the clones were looked for, or should have been, since the last answer
        self.failure = self.unrecorded = ""  # why it failed, if it could not write it in the history
        self.stopped = None  # the repository that was followed until its menu was used
        self.repositories, self.selected, self.scheduled = [], None, None
        self.kept, self.saving = copy.deepcopy(self.settings), 0  # as they are in their file; the timer to write them
        self._build()
        self._make_shortcuts()
        self._open()
        self.place = Place(self, "", self.settings["layout"], self.keep_settings, self._usual_size(), always=True)
        self.connect("size-allocate", lambda *_: GLib.idle_add(self._fit))
        for part in (self.paned, self.panel.split, self.panel, self.attention):
            part.on_change = self._remember_soon
        keep_keyboard(self, self._give_keyboard)
        self.connect("destroy", self._closed)
        self.connect("notify::is-active", lambda *_: (application.appearance.look(), self._came_back()))
        GLib.timeout_add_seconds(60, self._each_minute)
        self.show()

    def _open(self, thorough=False):
        """Opens the history, also again if it was replaced. Whatever its state, there is a window whose menu works.

        If it cannot be shown, it is opened ``thorough``: something in it may be wrong that SQLite does not see.
        """
        for one in self.preferences, self.stack.get_child_by_name("first run"):
            if one:
                one.destroy()  # it has this history, or none
        self._close()
        try:
            self.store = open_history(thorough=thorough)
            self.panel.store = self.store
            self.notes += self.store.take_notes()
            if self.store.last_success():
                self.settings["ready"] = True
            if self.settings["ready"]:
                self._show_content()
            else:
                self._show_first_run()
        except Exception as error:
            reason = words.reason(error)
            if not isinstance(error, (TooRecent, sqlite3.OperationalError, OSError)):
                if not thorough:
                    self._open(thorough=True)
                    return
                traceback.print_exc()
                reason = "Something in it cannot be read, and there is no good copy of it"
            self._close()
            if str(config.data_folder()) not in reason:
                reason = f"{reason.rstrip('.')}: {config.history_file()}"
            self.problem.set_text(f"The history cannot be opened.\n\n{reason}")
            self._show_page("problem")
            self._show_message()
        else:
            self._watch_collections()

    def _close(self, *_):
        """The history, before it is opened again or when the window is closed."""
        if self.store:
            self.store.close()
        self.store = None  # a collection that ends later has nothing to show any more

    def _closed(self, *_):
        self._remember()
        self._close()
        if self.help:
            self.help.destroy()

    # ------------------------------------------------------------------------ building

    def _build(self):
        toolbar = self._make_toolbar()
        self.messages = Gtk.InfoBar(no_show_all=True, margin_top=6, margin_bottom=6)  # apart from the progress bar
        self.message = label(wrap=True, selectable=True, can_focus=False, max_width_chars=200)
        self.message.show()
        self.messages.get_content_area().add(self.message)
        self.messages.connect("response", self._message_answered)
        layout = self.settings["layout"]
        self.attention = AttentionList(
            self._open_item, self._set_done, bool(layout.get("attention")), bool(layout.get("unfolded"))
        )
        self.list = RepositoryList(self._select, self._menu_of, self.settings["sort"], self._sorted)
        self.panel = Panel(self.actions, self.settings)
        self.paned = Split(self.list, self.panel, self.list, self._usual_list_width, layout.get("list", 0))
        content = box(self.attention, vertical=True, spacing=8, margin_top=4)
        content.pack_start(self.paned, True, True, 0)
        self.problem = label(wrap=True, selectable=True, can_focus=False)
        self.stack = Gtk.Stack()
        self.stack.add_named(content, "content")
        self.nothing = label(halign=Gtk.Align.CENTER)
        self.choose = button("Choose the repositories…", clicked=lambda: self.show_preferences("Repositories"))
        self.stack.add_named(self._make_page(self.nothing, self.choose), "nothing")
        self.stack.add_named(self._make_page(self.problem, button("Try again", clicked=self._open)), "problem")
        self.progress = Progress()
        page = box(toolbar, self.progress, self.messages, vertical=True, spacing=0)
        page.pack_start(self.stack, True, True, 0)
        self.add(page)
        page.show_all()

    # ------------------------------------------------------------------------ what is found again at the next start

    def _usual_size(self):
        """Wide enough for the columns and for all the figures in one row, if the screen is."""
        needed = self.list.natural_width(len(self.settings["columns"])) + self.panel.natural_width() + 10
        width = min(max(USUAL[0], needed), screen().width * 9 // 10)
        return width, max(USUAL[1], width * 5 // 8)

    def _usual_list_width(self, length):
        """What the columns need, but no more than half of the window."""
        return min(self.list.natural_width(), length // 2)

    def forget_sizes(self):
        """Those of the parts: the window keeps its own."""
        self.paned.forget()
        self.panel.split.forget()

    def _fit(self):
        if self.get_mapped():
            self.attention.fit(self.get_size()[1])

    def _remember_soon(self):
        """Soon after the last change, and not only at the end: the session may end while the window is open."""
        self._forget_timer()
        self.saving = GLib.timeout_add(SOON, self._remember)

    def _forget_timer(self):
        if self.saving:
            GLib.source_remove(self.saving)
        self.saving = 0

    def _remember(self):
        """What is shown, and how. Each window remembers its own place (see Place)."""
        self._forget_timer()
        keep(
            self.settings["layout"], list=self.paned.size or None, lists=self.panel.split.size or None,
            attention=int(self.attention.complete) or None, unfolded=int(self.attention.unfolded) or None,
        )  # fmt: skip
        if self.repositories:  # else nothing is shown, for a while maybe
            names = {repository.id: repository.name for repository in self.repositories}
            figure, unit = self.panel.metric, self.panel.unit
            keep(self.settings["last"], repository=names.get(self.selected), figure=figure, unit=unit)
        self.keep_settings()

    def keep_settings(self):
        """What changed without being asked for, if anything did: no message when it cannot be written."""
        if self.settings != self.kept:
            with contextlib.suppress(OSError):
                self._write_settings()

    def _write_settings(self):
        config.save(self.settings)
        self.kept = copy.deepcopy(self.settings)

    @staticmethod
    def _make_page(text, action):
        action.set_halign(Gtk.Align.CENTER)
        return box(text, action, vertical=True, spacing=16, margin=30, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)

    def _show_page(self, name):
        """The search, the periods and the collection are of no use without figures; the menu always is."""
        self.stack.set_visible_child_name(name)
        self.tools.set_visible(name in ("content", "nothing"))

    def _make_toolbar(self):
        self.search = Gtk.SearchEntry(placeholder_text="Search repositories", width_chars=8, max_width_chars=22)
        self.search.connect("search-changed", lambda entry: self.list.search(entry.get_text()))
        self.search.connect("activate", self._choose_found)  # the Enter key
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
        self.updated = label(dim=True)
        self.refresh = button(icon="view-refresh-symbolic", help="Collect now (F5)", clicked=self.collect)
        self.menu = menu(("Preferences", self.show_preferences), ("Help", self.show_help), ("About", self.show_about))
        self.menu.set_halign(Gtk.Align.END)
        self.tools = box(self.search, periods, spacing=8)
        for widget in (self.refresh, self.updated, self.failures):
            self.tools.pack_end(widget, False, False, 0)
        toolbar = box(spacing=8, margin=8, margin_bottom=0)
        toolbar.pack_end(Gtk.MenuButton(label="Menu", popup=self.menu), False, False, 0)
        toolbar.pack_start(self.tools, True, True, 0)
        return toolbar

    def _make_shortcuts(self):
        keys = Gtk.AccelGroup()
        self.add_accel_group(keys)
        for key, action in {
            "F5": self.collect, "F1": self.show_help, "<Control>q": self.destroy,
            "<Control>f": self._start_search, "<Control>comma": self.show_preferences,
        }.items():  # fmt: skip
            keys.connect(
                *Gtk.accelerator_parse(key), Gtk.AccelFlags.VISIBLE, lambda *_, action=action: action() or True
            )
        keys.connect(Gdk.KEY_Escape, 0, Gtk.AccelFlags.VISIBLE, lambda *_: self._stop_search())

    # ------------------------------------------------------------------------ content

    def _show_first_run(self):
        self.stack.add_named(FirstRun(self.store, self.settings, self._first_run_finished), "first run")
        self.stack.show_all()
        self._show_page("first run")
        self._show_message()

    def _first_run_finished(self):
        self.settings["ready"] = True
        self._save_settings()
        page = self.stack.get_child_by_name("first run")
        self._show_content()
        page.destroy()

    def _show_content(self):
        self.actions.clones = clones.remembered()
        if self.selected is None:  # at the start: the one that was left, whatever its name is now
            self.list.chosen = self.store.find(name=self.settings["last"].get("repository"))
        self.reload()
        if not self.store:
            return  # another one took its place, which cannot be opened: the window says so
        self._give_keyboard()
        self.find_clones()
        in_background(self, schedule.state, self._schedule_read)
        in_background(self, update.replace_old_entry, lambda _: None)
        self._collect_if_stale()

    def _save_settings(self):
        try:
            self._write_settings()
        except OSError as error:
            say(self, "The settings could not be written", words.reason(error))

    def reload(self, only=()):
        """Reads the history again, or that of some repositories. The selection and the position are kept."""
        if not self.store.is_current():
            self._open()
            return
        if not self.settings["ready"]:
            return  # the page of the first start stays until “Start”, also after an import
        self.today = datetime.now(timezone.utc).date()
        rows = {row["id"]: row for row in self.store.repositories()}
        if only:
            read = {number: figures.read(self.store, rows[number]) for number in only if number in rows}
            self.repositories = [read.get(known.id, known) for known in self.repositories]
        else:
            self.repositories = figures.load(self.store, self.settings)
        names = {}
        for row in self.store.rows("SELECT * FROM names WHERE name NOT IN (SELECT name FROM repositories)"):
            names.setdefault(row["repository"], []).append(row["name"])
        self.actions.former_names = names
        if self.stopped and (self.stopped.id not in rows or rows[self.stopped.id]["choice"] != 0):
            self.stopped = None  # it is followed again, or forgotten
        self._show_list()
        self._show_attention()
        self._show_state()
        if self.preferences and not only:
            self.preferences.show_repositories()

    def _show_list(self):
        self.list.show_repositories(self.repositories, self.settings["columns"], self.settings["period"], self.today)
        self.nothing.set_text(
            "Looking for your repositories on GitHub…" if self.following else "No repository is followed."
        )
        self.choose.set_visible(not self.following)
        self._show_page("content" if self.repositories else "nothing")
        self._show_selected()
        if not self.get_focus():  # there was nothing to give it to
            self._give_keyboard()

    def _select(self, number):
        self.selected = number
        self._show_selected()
        self._remember_soon()

    def _sorted(self, order):
        self.settings["sort"] = order
        self._save_settings()

    def _give_keyboard(self):
        """To what the page is for. What is not shown would take it too, and nobody could use it any more."""
        page = self.stack.get_visible_child_name()
        if page == "content":
            self.list.take_keyboard()
        elif page == "nothing" and self.choose.get_visible():
            self.choose.grab_focus()
        else:
            self.stack.child_focus(Gtk.DirectionType.TAB_FORWARD)  # the first control of the page

    def _start_search(self):
        if self.tools.get_visible():
            self.search.grab_focus()

    def _choose_found(self, entry):
        self.list.search(entry.get_text())  # the last letters may have been typed just now
        if self.list.choose_first():
            self.list.names.grab_focus()

    def _stop_search(self):
        """Wherever the keyboard is. Returns whether there was a search."""
        if not self.tools.get_visible() or not (self.search.get_text() or self.search.is_focus()):
            return False
        self.search.set_text("")
        self._give_keyboard()
        return True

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
            self._save_settings()
            self._show_list()
            self._remember_soon()  # the days may be grouped in another way

    def _menu_of(self, repository):
        stop = "Stop following", lambda: self._stop_following(repository)
        return menu(*self.actions.pages(repository), None, *self.actions.terminal(repository), stop)

    def _stop_following(self, repository):
        """A message says what this means, and can undo it."""
        self.store.choose(repository.id, False)
        self.stopped = repository
        self.reload()

    def _follow_again(self):
        self.store.choose(self.stopped.id, True)
        self.followed_changed()

    def _stopped_told(self):
        self.stopped = None
        self._show_message()

    # ------------------------------------------------------------------------ attention

    def _show_attention(self):
        present = [repository for repository in self.repositories if not repository.row["gone"]]
        items = notify.visible(self.store.attention(), {repository.id for repository in present})
        # What is asked of you is read first. That it was is seen at your repositories, or else at the end
        begun = any(repository.maintained for repository in present) or self.store.last_success()
        self.attention.show_items(items, bool(begun and all(repository.heard for repository in present)))
        news = notify.news(items)
        if news:
            with contextlib.suppress(sqlite3.OperationalError):
                self.store.mark("notified", news)  # seen here: the next collection does not repeat it
        self.set_title(f"{TITLE} – {notify.title_of(items)}" if items else TITLE)

    def _open_item(self, item):
        open_on_github(self, item["url"])

    def _set_done(self, items, done):
        """Returns whether it could be written."""
        try:
            if done:
                self.store.mark("done", items)
            else:
                self.store.bring_back(items)
        except sqlite3.OperationalError as error:
            say(self, "It could not be set aside" if done else "It could not be brought back", str(error))
            return False
        self._show_attention()
        return True

    # ------------------------------------------------------------------------ collections

    def _watch_collections(self):
        """A collection may also be started by the timer."""
        with contextlib.suppress(OSError):
            config.make_folder(config.state_folder())
        self.monitor = Gio.File.new_for_path(str(running.progress_file())).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", lambda *_: self._follow())
        self._follow()

    def collect(self):
        """Starts a collection in a process of its own: it goes on even if the window is closed."""
        if self.following or not self.store or not self.settings["ready"]:
            return
        command = [sys.executable, str(config.PROGRAM / "collector.py"), "--once", "--no-notification"]
        self.tried = datetime.now(timezone.utc)
        self.collector = Gio.Subprocess.new(
            command, Gio.SubprocessFlags.STDERR_PIPE | Gio.SubprocessFlags.STDOUT_SILENCE
        )
        self.collector.communicate_async(None, None, self._collected)
        self._follow()

    def followed_changed(self, unlisted=False):
        """What is followed from now on is read at once, and not the next day only.

        With ``unlisted``, an account was chosen: its repositories may not be known yet.
        """
        before = {repository.id for repository in self.repositories}
        self.reload()
        if not self.store:
            return
        last = self.store.last_success()
        day = words.parse(last).date() if last else self.today
        new = [repository for repository in self.repositories if repository.id not in before]
        if unlisted or any(repository.read_on < day and not repository.row["gone"] for repository in new):
            self.again = self.following  # a collection that is running has already listed what it reads
            self.collect()

    def _collected(self, process, result):
        _, _, errors = process.communicate_finish(result)
        lines = errors.get_data().decode(errors="replace").strip().splitlines()
        if process.get_successful():
            self.failure = ""
        elif lines and not process.get_if_signaled():
            self.failure = lines[-1]
        self.collector = None

    def _follow(self):
        if self.store and not self.following and self.settings["ready"] and (self.collector or running.progress()):
            self.following, self.failure = True, INTERRUPTED
            self.first = not self.store.value("SELECT count(*) FROM recovered")
            self.run, self.before = None, self.store.last_run()
            self.told, self.moved = {}, time.monotonic()
            self.refresh.set_sensitive(False)
            self.updated.get_style_context().remove_class("dim-label")
            self._show_list()
            self._show_message()
            self._show_progress()
            GLib.timeout_add(100, self._show_progress)

    def _show_progress(self):
        if self.store and not self.store.is_current():  # the collector found it damaged and replaced it
            self._open()
        if not self.store:
            self.following = False
            return GLib.SOURCE_REMOVE
        told = running.progress()
        if told or self.collector:
            self._tell_progress(told or self.told)
            return GLib.SOURCE_CONTINUE
        self.following = False
        self.refresh.set_sensitive(True)
        self.updated.get_style_context().add_class("dim-label")
        # A collection writes in the history why it stopped, unless this is what failed
        run = self.store.last_run()
        written = run and (not self.before or run["id"] > self.before["id"] or run["started"] == self.run)
        self.unrecorded = "" if written else self.failure
        complete = bool(written and not run["problem"])
        self.progress.stop(complete)
        self.reload()
        if self.preferences:
            self.preferences.show_collection("", complete)
        if self.again:
            self.again = False
            self.collect()
        return GLib.SOURCE_REMOVE

    def _tell_progress(self, told):
        """The figures of a repository are shown as soon as they are written."""
        text, share, total = "Looking at GitHub…", told.get("share"), told.get("what") and told.get("total")
        pause, more = told.get("until", 0) - time.time(), ""
        if total:
            several = words.plural(total, "repository", "repositories")
            text = f"Reading the {told['what']}, {told['done']} of {several}"
        if told != self.told or pause > 0:
            self.run, self.moved = told.get("started"), time.monotonic()
        elif time.monotonic() - self.moved > SLOW:
            text = "Waiting for GitHub…"
        if pause > 0:
            more = "\n".join(["", *([text] if total else []), LIMIT])
            text = f"Waiting {math.ceil(pause)} s: GitHub’s limit for a minute"
        former, self.told = self.told, told
        self.progress.show_share(text, share)
        self.updated.set_text(text)
        self.updated.set_tooltip_text(text + more)
        if self.preferences:
            self.preferences.show_collection(text, share)
        if total and not former.get("total"):
            self.reload()  # those that were just listed
        elif told.get("written", []) != former.get("written", []):
            self.reload(only=set(told["written"][len(former["written"]) :]))

    def _collect_if_stale(self):
        """Without being asked, but not again and again after a failure."""
        now, run = datetime.now(timezone.utc), self.store.last_run()
        last = self.store.last_success()
        attempts = [moment for moment in (self.tried, run and words.parse(run["finished"])) if moment]
        hours = [(now - moment).total_seconds() / 3600 for moment in attempts]
        # An age may be negative: the clock of the computer was wrong
        old = not last or abs((now - words.parse(last)).total_seconds()) / 3600 >= STALE
        if old and all(abs(age) >= PATIENCE for age in hours):
            self.collect()

    def _each_minute(self):
        if self.store and self.settings["ready"] and self.get_visible() and not self.following:
            if datetime.now(timezone.utc).date() != self.today:
                self.reload()  # another day begins on the chart
            else:
                self._show_updated()
                for grid in self.attention.grid, self.panel.activity:
                    tell_ages(grid)
                self._collect_if_stale()
        return GLib.SOURCE_CONTINUE

    # ------------------------------------------------------------------------ state and messages

    def _show_state(self):
        self._show_updated()
        count = len({row["name"] for row in self.store.last_failures()})
        self.failures.set_visible(bool(count))
        self.failures.set_label(f"{count} incomplete")
        self.failures.set_tooltip_text(
            "Some figures could not be read, or the history could not be copied. Click for the reasons."
        )
        told = [name for name in self.settings["refused"] if name in {r.name for r in self._refusals()}]
        if told != self.settings["refused"]:  # GitHub gives it again: another refusal will be said too
            self.settings["refused"] = told
            self._save_settings()
        self._show_message()

    def _show_updated(self):
        if self.following:
            return
        last = self.store.last_success()
        text = f"Updated {words.ago(last)}" if last else figures.never_complete(self.repositories)
        self.updated.set_text(text)
        when = f": {words.moment(last)}" if last else ""
        self.updated.set_tooltip_text(f"{text}{when}\n{figures.health(self.repositories, self.today)}")

    def _show_failures(self):
        lines = words.failures(self.store.last_failures())[:20]
        text = "The known figures were kept. The rest will be tried again at the next collection."
        say(self, "The last collection is not complete", "\n".join([*lines, "", text]))

    def _schedule_read(self, state):
        self.scheduled = state if isinstance(state, schedule.State) else None
        self._show_message()
        if self.preferences:
            self.preferences.show_schedule(state)

    def _show_message(self):
        """One message at a time; nothing if everything is fine."""
        found = self._message()
        self.messages.set_visible(bool(found))
        if not found:
            return
        text, kind, actions = found
        self.message.set_text(text)
        self.messages.set_message_type(kind)
        for child in self.messages.get_action_area().get_children():
            child.destroy()
        self.answers = [action for _, action in actions]
        for number, (name, _) in enumerate(actions):
            self.messages.add_button(name, number)

    def _message(self):
        """The most important thing to say: the text, its kind and the buttons."""
        if self.notes:
            return "\n".join(self.notes), Gtk.MessageType.INFO, [("OK", self._forget_notes)]
        if not self.store or not self.settings["ready"]:
            return None
        if self.stopped:
            text = f"{self.stopped.short} is no longer followed. Its history is kept, but its new figures are not read:"
            text = f"{text} GitHub forgets the visitors after 14 days. Preferences › Repositories also brings it back."
            actions = [("Follow it again", self._follow_again), ("OK", self._stopped_told)]
            return text, Gtk.MessageType.INFO, actions
        if self.following and self.first and self.repositories:
            return FIRST, Gtk.MessageType.INFO, []
        run, left = self.store.last_run(), figures.days_left(self.store.last_success(), self.today)
        reason = self.unrecorded or (run and run["problem"])
        if reason and not self.following:
            account = "Preferences", lambda: self.show_preferences("Account")
            action = account if "Preferences › Account" in reason else ("Try again", self.collect)
            return f"The last collection stopped. {reason}", Gtk.MessageType.WARNING, [action]
        if left is not None and not self.following:
            text = f"In {words.plural(left, 'day')}, figures will be lost." if left else "Figures are being lost."
            text = f"Nothing was collected for a while. {text}"
            return text, Gtk.MessageType.WARNING, [("Collect now", self.collect)]
        lost = [r for r in self._refusals() if r.name not in self.settings["refused"]]
        if lost:
            text = f"The traffic of {words.names([r.short for r in lost])} was known and is refused now."
            text = f"{text} The days that are not read within two weeks are lost. {lost[0].row['no_traffic']}"
            account = "Preferences", lambda: self.show_preferences("Account")
            return text, Gtk.MessageType.WARNING, [account, ("OK", self._refusals_told)]
        if self.scheduled and self.scheduled.broken:
            text = "The daily collection does not work: the program that it starts is not there any more."
            return text, Gtk.MessageType.WARNING, [("Repair it", self._enable_daily)]
        if self.scheduled and self.scheduled.elsewhere:
            return self.scheduled.elsewhere, Gtk.MessageType.WARNING, [("Repair it", self._enable_daily)]
        if self.scheduled and self.scheduled.mechanism and not self.scheduled.time and self.settings["remind_daily"]:
            actions = [("Collect every day", self._enable_daily), ("Not now", self._forget_daily)]
            return NO_DAILY, Gtk.MessageType.INFO, actions
        return None

    def _refusals(self):
        """The repositories whose traffic was known, and is refused now."""
        return [r for r in self.repositories if r.refused and (r.series["views"] or r.series["clones"])]

    def _refusals_told(self):
        self.settings["refused"] = [r.name for r in self._refusals()]
        self._save_settings()
        self._show_message()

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
            schedule.renew(time=schedule.usual_time(self.settings))
        except schedule.Impossible as reason:
            say(self, "The daily collection could not be set up", str(reason))
        in_background(self, schedule.state, self._schedule_read)

    # ------------------------------------------------------------------------ clones, preferences, about

    def _came_back(self):
        """From another program, which may have changed the clone that is shown, or made one that it was asked for."""
        if not (self.is_active() and self.store and self.repositories):
            return
        if any(map(self.actions.is_awaited, self.repositories)):
            self.find_clones()
        else:
            self.panel.show_clone()

    def find_clones(self):
        """Looks for the local clones in the background, which can take seconds: never twice at the same time."""
        self.searches += 1
        if self.searches > 1:
            return  # another one will follow, in the folders of that time

        def found(result):
            again, self.searches = self.searches > 1, 0
            if isinstance(result, dict):
                clones.remember(result)
                self.actions.clones = result
                if self.repositories:
                    self.panel.show_clone()
            if self.preferences and self.store:  # without a history, they have no tab about the clones
                self.preferences.show_clones()
            if again:
                self.find_clones()

        folders = list(self.settings["folders"])
        in_background(self, lambda: clones.find(folders), found)

    def settings_changed(self, key, unlisted=False):
        """Called after each change in the preferences: it is saved and applied at once."""
        self._save_settings()
        if key == "theme":
            self.get_application().show_theme(self.settings["theme"])
        elif key == "folders":
            self.find_clones()
        elif key in ("clones", "editor", "editor_command", "terminal", "terminal_command"):
            if self.repositories:
                self.panel.show_clone()
            if self.preferences and key == "clones":  # it may have been chosen beside “Open in…”
                self.preferences.show_clones_soon()
        elif key == "daily":
            in_background(self, schedule.state, self._schedule_read)
        elif key == "columns":
            if self.stack.get_visible_child_name() == "content":
                self._show_list()
            self.paned.forget()  # all of them are shown, also after the line was dragged
        elif key in ("repositories", "accounts", "private", "forks", "archived") and self.settings["ready"]:
            self.followed_changed(unlisted)

    def show_preferences(self, page=""):
        if self.preferences:
            self.preferences.show_page(page)
            self.preferences.present()
            return
        self.preferences = Preferences(self, page)

        def closed(*_):
            self.preferences = None
            first = self.stack.get_child_by_name("first run")
            if first:
                first.look_again()

        self.preferences.connect("destroy", closed)

    def show_help(self, section=""):
        """In a window of its own, that can stay open beside this one."""
        if not self.help:
            pages = HelpWindow(self.settings["layout"], self.keep_settings)
            if not pages.parts:  # this copy was made without the documents
                pages.destroy()
                open_page(self, f"{PAGE}#readme")
                return

            def closed(*_):
                self.help = None

            self.help = pages
            self.help.connect("destroy", closed)
        self.help.show_section(section)
        self.help.present()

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
        self.complained = False

    def show_theme(self, choice):
        if self.appearance:
            self.appearance.apply(choice)
        else:
            self.appearance = Appearance(choice)

    def failed(self, kind, error, trace):
        """An error that nobody expected is shown, once: the window may not do what was asked."""
        traceback.print_exception(kind, error, trace)
        if is_damaged(error) and self.window:
            GLib.idle_add(self.window._open)  # which replaces the history if it is damaged
            return
        if not self.complained and issubclass(kind, Exception):
            self.complained = True
            text = f"{kind.__name__}: {error}\n\nYou can report it on the page of the project: {PAGE}/issues"
            dialog = Gtk.MessageDialog(application=self, text="Something unexpected happened", secondary_text=text)
            dialog.add_button("Close", Gtk.ResponseType.CLOSE)
            dialog.connect("response", lambda *_: dialog.destroy())
            dialog.show_all()

    def do_activate(self):
        if not self.window:
            with contextlib.suppress(GLib.Error):  # a system that cannot read SVG pictures
                Gtk.Window.set_default_icon_from_file(str(ICON))
            add_style()
            self.window = Window(self)
        self.window.present_with_time(Gdk.CURRENT_TIME)
