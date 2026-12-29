"""The preferences. Each change applies at once."""

import threading
from pathlib import Path

from . import clones, config, exchange, figures, launch, notify, opening, running, schedule, signin, words
from .appearance import THEMES
from .choices import AccountChoice, OtherRepository, RepositoryChoice, SignInBox
from .gtk import Gdk, GLib, Gtk, Pango
from .listing import LONGEST
from .opening import open_history
from .places import Place, can_be_placed, keep
from .widgets import DropDown, Progress, box, button, changed, clear, in_background, keep_keyboard, label, say, scrolled

KINDS = {
    "review": "Someone asks for your review",
    "assigned": "An issue or a pull request is assigned to you",
    "failed": "The tests of a default branch fail",
    "waiting": "An issue, a pull request or a comment from outside waits for an answer",
}
MECHANISMS = {
    schedule.SYSTEMD: (
        "Your system starts it within five minutes after this time, with a timer of systemd that belongs to your"
        " account. It reads GitHub, most often in a few seconds, then ends: no program stays in the background, and"
        " nothing is added to the startup applications. If the computer is off or asleep at that time, it starts when"
        " the computer is used again."
    ),
    schedule.CRON: (
        "Your system starts it at this time, with cron. It reads GitHub, most often in a few seconds, then ends: no"
        " program stays in the background. If the computer is off or asleep at that time, the window collects when you"
        " open it."
    ),
    schedule.NOTHING: (
        "This computer has neither systemd nor cron, which would start it: the figures are collected when the window is"
        " open. Open it at least every ten days."
    ),
}
OFF = "It is off: the figures are collected only while the window is open. Once it is on,"
# What each tab is for, and the part of the help that tells more
TABS = {
    "Account": (
        "The program reads GitHub with your own sign-in, and never writes anything there. This is the account that it"
        " uses. Below, choose what is followed without being asked for each time, new repositories included.",
        "Account and repositories",
    ),
    "Repositories": (
        "The figures of the ticked repositories are collected every day and shown in the window. Without its tick, a"
        " repository leaves the window and is no longer read, but its history is kept: tick it again to get it back.",
        "Account and repositories",
    ),
    "Local clones": (
        "A local clone is a copy of a repository on this computer, made with “git clone”. With it, the window can open"
        " the files in your editor or in a terminal, tell whether GitHub has newer commits, and bring them. The figures"
        " do not need it.",
        "Local clones",
    ),
    "Collection": (
        "GitHub shows the visitors of the last 14 days, then forgets them. The collection reads the figures and keeps"
        " them on this computer, for years. Once a day is enough.",
        "The collection",
    ),
    "Notifications": (
        "After the daily collection, a notification can tell what is new and needs your attention. Choose what is worth"
        " one.",
        "Notifications",
    ),
    "Appearance": ("How the window looks. Each change applies at once.", "The window"),
    "Tools": (
        "The programs that open a local clone, with the button “Open in…” beside the name of a repository, and with"
        " “Open a terminal” in the list next to this button.",
        "Local clones",
    ),
    "Data": (
        "The whole history is on this computer, and nowhere else. Here you can save it in one file, take it to another"
        " computer, or erase a repository from it.",
        "Your data",
    ),
}
NOTIFICATION = (
    "It is an ordinary notification of your desktop, like those of your other programs. The daily collection sends it"
    " when it ends: no program stays in the background for it, and nothing is added to the startup applications. What"
    " you have already seen in the window is not told again."
)
CLICK = {
    schedule.SYSTEMD: "A click on it opens the window. The collection waits ten minutes for this click, then it ends.",
    schedule.CRON: "A click on it does not open the window: cron does not know your desktop.",
}
NO_NOTIFICATION = "The daily collection is off: no notification will come. Turn it on under Collection."
NO_LONGER = "The daily collection does not work any more: no notification will come. See why under Collection."
NEVER_ONE = "This computer cannot collect every day by itself: no notification will come. The window tells what is new."
EXAMPLE = "1 item needs your attention", "my-project: alice asks for your review: Larger letters for the headings"
SHOWN = "Your desktop has received it. If you do not see it, it is maybe set not to disturb you."
NOT_SHOWN = "This desktop has no service that shows notifications."
GIVEN_BACK = (
    "If you follow it again later, only what GitHub still knows is read again: the dates of its stars, forks, issues"
    " and pull requests, and the last 14 days of its visitors."
)
MINUTES = [f"{minute:02}" for minute in range(0, 60, 5)]  # those that are proposed
USUAL = 860, 700  # pixels
ANOTHER, NO_CLONE = "another", ""  # choices beside the clones that were found


class Preferences(Gtk.Dialog):
    """Without a history, since it cannot be opened, only what does not need it is shown."""

    def __init__(self, main, page=""):
        super().__init__(title="Preferences", transient_for=main, destroy_with_parent=True)
        self.main, self.settings, self.store = main, main.settings, main.store
        self.set_modal(not self.settings["ready"])  # the page of the first start asks for the same things
        self.set_border_width(8)
        self.working = False  # an export or an import must not be interrupted
        self.connect("response", lambda *_: self.working or self.destroy())
        self.connect("delete-event", lambda *_: self.working)
        self.book = Gtk.Notebook()
        self.progress, self.doing = Progress(), label(dim=True, hexpand=True)
        self.leave = button("Close", clicked=lambda: self.response(Gtk.ResponseType.CLOSE))
        pages = {
            "Account": self._account, "Repositories": self._repositories, "Local clones": self._clones,
            "Collection": self._collection, "Notifications": self._notifications, "Appearance": self._appearance,
            "Tools": self._tools, "Data": self._data,
        }  # fmt: skip
        if not self.store:
            pages = {name: pages[name] for name in ("Collection", "Notifications", "Appearance", "Tools")}
        for title, make in pages.items():
            content = box(label(TABS[title][0], wrap=True), Gtk.Separator(), vertical=True, spacing=8, margin=14)
            make(content)
            whole = title == "Repositories"  # its list has its own bar
            self.book.append_page(content if whole else scrolled(content), Gtk.Label(label=title))
        self._fill()
        self.get_content_area().show_all()
        size = max(USUAL[0], self.get_preferred_width()[0]), USUAL[1]  # all the tabs are seen, whatever the letters
        self.place = Place(self, "preferences", self.settings["layout"], main.keep_settings, size)
        self.book.set_scrollable(True)  # if the screen is too small for this
        self.show()
        self.book.connect("switch-page", lambda _, child, number: self._keep(tab=self.book.get_tab_label_text(child)))
        self.show_page(page or self.settings["last"].get("tab"))
        self.leave.grab_focus()
        keep_keyboard(self, self.book.grab_focus)  # on the name of the tab

    def _fill(self):
        """The pages take all the room: what is going on is told beside the buttons."""
        area = self.get_content_area()
        for unused in area.get_children():  # the place of the buttons of GTK
            unused.set_no_show_all(True)
            unused.hide()
        help_button = button("Help", help="More about this tab (F1)", clicked=self._show_help)
        area.set_spacing(6)
        area.pack_start(self.book, True, True, 0)
        area.pack_start(self.progress, False, False, 0)
        area.pack_start(box(help_button, self.doing, self.leave, spacing=10), False, False, 0)
        keys = Gtk.AccelGroup()
        self.add_accel_group(keys)
        keys.connect(Gdk.KEY_F1, 0, Gtk.AccelFlags.VISIBLE, lambda *_: self._show_help() or True)

    def _show_help(self):
        title = self.book.get_tab_label_text(self.book.get_nth_page(self.book.get_current_page()))
        self.main.show_help(TABS[title][1])

    def show_page(self, title):
        for number, child in enumerate(self.book.get_children()):
            if self.book.get_tab_label_text(child) == title:
                self.book.set_current_page(number)

    def _keep(self, **shown):
        """For the next time."""
        keep(self.settings["last"], **shown)
        self.main.keep_settings()

    # ------------------------------------------------------------------------ pieces

    def _change(self, key, value):
        if self.settings[key] != value:
            self.settings[key] = value
            self.main.settings_changed(key)

    @staticmethod
    def _title(page, text):
        page.pack_start(label(f"<b>{text}</b>", markup=True, margin_top=6), False, False, 0)

    def _line(self, page, text, widget, note=""):
        """A sentence on the left, its control on the right."""
        sentences = box(label(text, wrap=True), vertical=True, spacing=0, hexpand=True, valign=Gtk.Align.CENTER)
        if note:
            sentences.add(label(note, dim=True, wrap=True))
        widget.set_valign(Gtk.Align.CENTER)
        widget.get_accessible().set_name(text)
        page.pack_start(box(sentences, widget, spacing=16), False, False, 0)

    def _check(self, page, text, active, changed):
        check = Gtk.CheckButton(label=text, active=active)
        check.get_child().set_properties(wrap=True, xalign=0)
        check.connect("toggled", lambda widget: changed(widget.get_active()))
        page.pack_start(check, False, False, 0)
        return check

    def _setting(self, page, key, text):
        return self._check(page, text, self.settings[key], lambda active: self._change(key, active))

    # ------------------------------------------------------------------------ account and repositories

    def _account(self, page):
        self._title(page, "Sign-in")
        self.sign_in = SignInBox(self.settings, self._account_found)
        page.pack_start(self.sign_in, False, False, 0)
        self.forget_token = button("Remove the token from the keyring", clicked=self._forget_token, no_show_all=True)
        page.pack_start(box(self.forget_token), False, False, 0)
        self._title(page, "Follow automatically, new repositories included")
        self.accounts = AccountChoice(self.settings, self._follow_account)
        page.pack_start(self.accounts, False, False, 0)
        for key, text in (
            ("private", "Private repositories too"),
            ("forks", "Forks too"),
            ("archived", "Archived repositories too"),
        ):
            self._setting(page, key, text).connect("toggled", lambda *_: self.choice.fill())
        page.pack_start(label("You can choose them one by one under Repositories.", dim=True), False, False, 0)

    def _repositories(self, page):
        self.choice = RepositoryChoice(self.store, self.settings, lambda: self.main.settings_changed("repositories"))
        page.pack_start(self.choice, True, True, 0)
        self._title(page, "Add a repository of someone else")
        text = "Its stars, forks, issues and releases are followed. GitHub shows its traffic to its maintainers only."
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        page.pack_start(OtherRepository(self._other_added), False, False, 0)

    def show_repositories(self):
        """Called by the window each time that it has read the history: what one tab changes is seen in the others."""
        self.choice.fill()
        self.show_clones()
        self.state.set_text(self._collection_state())
        self._show_data()

    def _account_found(self, account):
        self.accounts.show_account(account)
        self.forget_token.set_visible("keyring" in account.origin)
        self.choice.fill(account.login)
        if self.settings["ready"]:
            self.main.followed_changed()  # last: it may close the preferences

    def _follow_account(self, _login, followed):
        self.choice.fill()
        self.main.settings_changed("accounts", unlisted=followed)

    def _other_added(self):
        self.choice.fill()
        self.main.settings_changed("repositories")

    def _forget_token(self):
        try:
            signin.keep_in_keyring("")
        except signin.NoKeyring as reason:
            say(self, "The token could not be removed", str(reason))
        self.forget_token.hide()
        self.sign_in.look()  # shows how to sign in again

    # ------------------------------------------------------------------------ local clones

    def _clones(self, page):
        self._title(page, "The clone of each followed repository")
        text = (
            "They are found automatically. If a repository has several, a backup for example, choose the right one: the"
            " others are left as they are. If one was not found, choose its folder, or leave it so if you have none."
        )
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        self.found = Gtk.Grid(column_spacing=16, row_spacing=6)
        page.pack_start(self.found, False, False, 0)
        self._title(page, "The folders where they are looked for")
        text = "With the folders inside them, five levels deep, hidden ones included. This is done at each start."
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        self.folders = box(vertical=True)
        page.pack_start(self.folders, False, False, 0)
        self.search_again = button("Search again", clicked=self._search_clones)
        page.pack_start(box(button("Add a folder…", clicked=self._add_folder), self.search_again), False, False, 0)
        self._show_folders()
        self.show_clones()

    def _searched(self):
        return self.settings["folders"] or [str(Path.home())]

    def _show_folders(self):
        clear(self.folders)
        for folder in self._searched():
            text = "Your home folder" if folder == str(Path.home()) else words.path(folder)
            line = box(label(text, hexpand=True))
            if len(self._searched()) > 1:  # at least one is needed
                line.add(button("Remove", clicked=lambda folder=folder: self._remove_folder(folder), flat=True))
            self.folders.add(line)
        self.folders.show_all()

    def _choose_folder(self, title, action):
        return self._choose_path("clones", title, Gtk.FileChooserAction.SELECT_FOLDER, action)

    def _choose_path(self, what, title, kind, action, name=""):
        """What the user chooses, or None. It begins where such a thing was chosen the last time."""
        chooser = Gtk.FileChooserNative.new(title, self, kind, action, "Cancel")
        before = self.settings["last"].get(what, "")
        chooser.set_current_folder(before if Path(before).is_absolute() and Path(before).is_dir() else str(Path.home()))
        if name:
            chooser.set_current_name(name)
            chooser.set_do_overwrite_confirmation(True)
        if chooser.run() != Gtk.ResponseType.ACCEPT:
            return None
        chosen = chooser.get_filename()
        self._keep(**{what: str(Path(chosen).parent)})
        return chosen

    def _add_folder(self):
        folder = self._choose_folder("Add a folder", "Add")
        if folder:
            self._change("folders", sorted({*self._searched(), folder}))
            self._show_folders()

    def _remove_folder(self, folder):
        self._change("folders", [other for other in self._searched() if other != folder])
        self._show_folders()

    def _search_clones(self):
        self.search_again.set_sensitive(False)
        self.main.find_clones()

    def show_clones(self):
        """Called by the window each time that it has looked for the clones."""
        self.search_again.set_sensitive(True)
        repositories, actions = self.main.repositories, self.main.actions
        shown = [
            (one.id, one.name, actions.found(one), actions.folders(one), actions.missing(one)) for one in repositories
        ]
        if not changed(self.found, shown):
            return
        clear(self.found)
        titles = words.titles([repository.name for repository in repositories])
        for row, repository in enumerate(repositories):
            title, found = titles[repository.name], actions.found(repository)
            name = label(title, width_chars=min(len(title), LONGEST), max_width_chars=LONGEST)
            name.set_tooltip_text(repository.name)
            self.found.attach(name, 0, row, 1, 1)
            self.found.attach(self._clone_choice(repository, found), 1, row, 1, 1)
            self.found.attach(label(f"{len(found)} found" if len(found) > 1 else "", dim=True), 2, row, 1, 1)
        if not titles:
            self.found.attach(label("No repository is followed yet."), 0, 0, 1, 1)
        self.found.show_all()

    def _clone_choice(self, repository, found):
        """The same control for every repository, whatever was found."""
        choice = DropDown(hexpand=True)
        for renderer in choice.get_cells():
            renderer.props.ellipsize = Pango.EllipsizeMode.MIDDLE  # a long path does not take the place of the name
        missing = self.main.actions.missing(repository)
        if missing:
            choice.append(missing, f"Not there: {words.path(missing)}")
        for folder in found:
            choice.append(folder, words.path(folder))
        if not found and not missing:
            choice.append(NO_CLONE, "Not found")
        choice.append("line", "")
        choice.set_row_separator_func(lambda model, position: model[position][1] == "line")
        choice.append(ANOTHER, "Choose another folder…" if found or missing else "Choose its folder…")
        if found or missing:
            choice.append(NO_CLONE, "None: do not use any")
        used = next(iter(self.main.actions.folders(repository)), missing)
        choice.set_active_id(used)  # or NO_CLONE
        choice.set_tooltip_text(used or None)
        choice.get_accessible().set_name(f"Clone of {repository.name}")
        choice.connect("changed", lambda _: self._clone_chosen(repository, choice.get_active_id()))
        return choice

    def _clone_chosen(self, repository, folder):
        if folder == ANOTHER:
            folder = self._choose_folder(f"The clone of {repository.name}", "Choose")
            if folder and Path(folder).name == ".git":  # where the dialog leads who types the address of the clone
                folder = str(Path(folder).parent)
            problem = folder and clones.why_not(folder, self.main.actions.names(repository))
            if problem:
                say(self, f"{words.path(folder)} cannot be used", problem)
            if problem or not folder:
                self.found.content = None  # this line shows something else than what is used
                self.show_clones_soon()
                return
        self.settings["clones"][repository.name] = folder
        self.main.settings_changed("clones")

    def show_clones_soon(self):
        """After a choice: once GTK does not use the list where it was made any more, since the lines are made again."""
        GLib.idle_add(lambda: self.show_clones() if self.main.preferences is self else None)

    # ------------------------------------------------------------------------ collection

    def _collection(self, page):
        self.daily = Gtk.Switch()
        self.hour, self.minute = DropDown(), DropDown()
        for hour in range(24):
            self.hour.append(f"{hour:02}", f"{hour:02}")
        self.time = box(self.hour, label(":"), self.minute, spacing=4)
        self.mechanism = label(dim=True, wrap=True)
        self.take = button("Use this copy", clicked=self._take_daily, no_show_all=True)
        self._line(page, "Collect every day, even when the window is closed", self.daily)
        self._line(page, "Time (hour and minutes)", self.time)
        for combo, name in ((self.hour, "Hour of the daily collection"), (self.minute, "Minutes of this hour")):
            combo.get_accessible().set_name(name)
        page.pack_start(self.mechanism, False, False, 0)
        page.pack_start(box(self.take), False, False, 0)
        page.pack_start(Gtk.Separator(margin_top=6), False, False, 0)
        self.state = label(wrap=True, selectable=True, can_focus=False)
        page.pack_start(self.state, False, False, 0)
        self.collect = button("Collect now", clicked=self.main.collect)
        page.pack_start(box(self.collect), False, False, 0)
        self.show_collection("")
        self.daily.set_sensitive(False)
        self.time.set_sensitive(False)
        self.reading, self.changing, self.changes = True, threading.Lock(), 0
        self.daily.connect("notify::active", lambda *_: self._daily_changed())
        for combo in (self.hour, self.minute):
            combo.connect("changed", lambda *_: self._daily_changed())
        in_background(self, schedule.state, self.show_schedule)

    def show_collection(self, text, share=None):
        """Called by the window while it follows a collection, whoever started it, then with no text at its end."""
        self.collect.set_sensitive(bool(self.store) and not text)
        if not text:
            self.state.set_text(self._collection_state())
        if not self.working:
            self._show_doing(text, share)

    def _show_doing(self, text, share=None):
        self.doing.set_text(text)
        if text:
            self.progress.show_share(text, share)
        else:
            self.progress.stop(complete=bool(share))

    def _collection_state(self):
        if not self.store:
            return "The history cannot be opened: nothing can be collected."
        last, run = self.store.last_success(), self.store.last_run()
        never = f"{figures.never_complete(self.main.repositories)}."
        lines = [f"Last collection: {words.moment(last)}." if last else never]
        if run and run["problem"]:
            lines.append(f"The last attempt stopped: {run['problem']}")
        lines.append(figures.health(self.main.repositories, self.main.today))
        return "\n".join(lines)

    def show_schedule(self, state):
        """Also called by the window each time that it has read it: a button of its messages can change it."""
        if self.changes:  # what it was before; the window will read it again
            return
        self.reading = True
        if isinstance(state, schedule.State):
            hour, minute = (state.time or schedule.usual_time(self.settings)).split(":")
            self.minute.remove_all()
            for proposed in sorted({*MINUTES, minute}):  # it may have been chosen with a command
                self.minute.append(proposed, proposed)
            self.hour.set_active_id(hour)
            self.minute.set_active_id(minute)
            self.daily.set_active(bool(state.time))
            self.daily.set_sensitive(bool(state.mechanism) and not state.foreign)
            self.time.set_sensitive(bool(state.time) and not state.foreign)
            text = MECHANISMS[state.mechanism]
            if state.time:
                text += f"\nNext one: {words.day(state.next())}, {state.next():%H:%M}."
            elif state.mechanism:
                text = f"{OFF} {text[0].lower()}{text[1:]}"
            if state.broken:
                text = f"It does not work: its program is not there any more ({state.program or 'unknown'})."
            elif state.foreign:
                text += f"\nIt is that of another copy of the program: {words.path(state.program)}"
            elif state.elsewhere:
                text += f"\n{state.elsewhere}"
            self.take.set_label("Repair it" if state.elsewhere else "Use this copy")
            self.take.set_visible(bool(state.broken or state.foreign or state.elsewhere))
            self.mechanism.set_text(text)
            self._show_how(state)
        else:
            self.mechanism.set_text(str(state))
        self.reading = False

    def _daily_changed(self):
        if self.reading:
            return
        active, time = self.daily.get_active(), f"{self.hour.get_active_id()}:{self.minute.get_active_id()}"
        self.settings["daily_time"] = time  # saved once this is done
        self._change_daily(lambda: schedule.enable(time) if active else schedule.disable())

    def _take_daily(self):
        """That of a copy that is not there any more, that you do not want to use, or that uses other folders."""
        self._change_daily(lambda: schedule.renew(replace=True))

    def _change_daily(self, change):
        """One change after the other, since they write the same files. Only the last one that was asked for counts."""
        self.asked, self.changes = change, self.changes + 1

        def work():
            with self.changing:
                self.asked()

        def done(problem):
            self.changes -= 1
            if isinstance(problem, Exception):
                say(self, "The daily collection was not changed", str(problem))
            if not self.changes:
                self.main.settings_changed("daily")  # it reads what it is now, whatever was asked, and tells it here

        in_background(self, work, done)

    # ------------------------------------------------------------------------ notifications, appearance

    def _notifications(self, page):
        switch = Gtk.Switch(active=self.settings["notify"])
        self._line(page, "Notify me after the daily collection", switch, "One in all, and only if something is new.")
        kinds = box(vertical=True, spacing=8, margin_start=12)
        for kind, text in KINDS.items():
            active = self.settings["notify_kinds"].get(kind, True)
            self._check(kinds, text, active, lambda active, kind=kind: self._notify(kind, active))
        page.pack_start(kinds, False, False, 0)
        switch.connect("notify::active", lambda *_: self._change("notify", switch.get_active()))
        switch.bind_property("active", kinds, "sensitive", 2)  # also now
        self._title(page, "How it works")
        self.how = label(NOTIFICATION, dim=True, wrap=True)
        page.pack_start(self.how, False, False, 0)
        self.example, self.shown = button("Show an example", clicked=self._show_example), label(dim=True, wrap=True)
        page.pack_start(box(self.example, self.shown, spacing=10), False, False, 0)

    def _notify(self, kind, active):
        self.settings["notify_kinds"][kind] = active
        self.main.settings_changed("notify_kinds")

    def _show_how(self, state):
        """What a notification depends on: the daily collection of this computer."""
        if state.time:
            text = NO_LONGER if state.broken else CLICK[state.mechanism]
        else:
            text = NO_NOTIFICATION if state.mechanism else NEVER_ONE
        self.how.set_text(f"{NOTIFICATION}\n{text}")

    def _show_example(self):
        self.example.set_sensitive(False)

        def done(shown):
            self.example.set_sensitive(True)
            self.shown.set_text(SHOWN if shown is True else NOT_SHOWN)

        in_background(self, lambda: notify.send(*EXAMPLE, wait=0), done)

    def _appearance(self, page):
        self._line(
            page, "Theme", self._combo(THEMES, self.settings["theme"], lambda value: self._change("theme", value))
        )
        self._title(page, "Columns of the list on the left")
        text = (
            "As many as you like. If they do not fit, widen the window, drag the line between the list and the figures,"
            " or use the bar under the columns: the names stay where they are. A click on the title of a column sorts"
            " the list."
        )
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        self.columns, grid = {}, Gtk.Grid(column_spacing=40, row_spacing=6)
        rows = (len(figures.METRICS) + 1) // 2
        for number, (key, metric) in enumerate(figures.METRICS.items()):
            check = self.columns[key] = Gtk.CheckButton(label=metric.name, active=key in self.settings["columns"])
            check.connect("toggled", lambda _: self._columns_changed())
            grid.attach(check, number // rows, number % rows, 1, 1)
        page.pack_start(grid, False, False, 0)
        self._title(page, "Size of each part")
        text = (
            "Drag the lines between the list, the chart and the recent activity to see more of what matters to you. At"
            " the next start, you find them again, with the size and the place of each window, and what was shown last."
        )
        if not can_be_placed():
            text += " This desktop uses Wayland: it chooses the place of the windows by itself."
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        page.pack_start(box(button("Back to the usual sizes", clicked=self.main.forget_sizes)), False, False, 0)

    def _columns_changed(self):
        self._change("columns", [key for key, check in self.columns.items() if check.get_active()])

    @staticmethod
    def _combo(choices, active, changed):
        combo = DropDown()
        for key, text in choices.items():
            combo.append(key, text)
        combo.set_active_id(active)
        combo.connect("changed", lambda *_: changed(combo.get_active_id()))
        return combo

    # ------------------------------------------------------------------------ tools

    def _tools(self, page):
        editors = {editor.key: editor.name for editor in launch.editors()}
        names = {
            name: {"x-terminal-emulator": "The usual one of the system"}.get(name, name) for name in launch.terminals()
        }
        self._program(page, "Editor", "editor", editors, "emacs {folder}")
        self._program(page, "Terminal", "terminal", names, "xterm -e")
        text = "To write a command yourself, choose “My own command”: {folder} stands for the folder of the clone."
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)

    def _program(self, page, title, key, found, example):
        choices = {**found, launch.OWN: "My own command"}
        chosen = self.settings[key] if self.settings[key] in choices else next(iter(choices))
        command = Gtk.Entry(text=self.settings[f"{key}_command"], placeholder_text=example, width_chars=32)
        command.set_no_show_all(True)
        command.set_visible(chosen == launch.OWN)

        def written(_entry):
            self._change(f"{key}_command", command.get_text().strip())
            self._change(key, launch.OWN)  # with no program found, this only choice was shown and never chosen

        def changed(value):
            command.set_visible(value == launch.OWN)
            self._change(key, value)

        command.connect("changed", written)
        self._line(
            page, title, self._combo(choices, chosen, changed), "" if found else "None was found on this computer."
        )
        page.pack_start(box(command, halign=Gtk.Align.END), False, False, 0)

    # ------------------------------------------------------------------------ data

    def _data(self, page):
        self.about_data = label(wrap=True, selectable=True, can_focus=False)
        page.pack_start(self.about_data, False, False, 0)
        self._line(
            page,
            "Export",
            button("Export…", clicked=self._export),
            "The whole history in one file, with tables that a spreadsheet can open.",
        )
        self._line(
            page,
            "Import",
            button("Import…", clicked=self._import),
            "Adds an export, or the database of another computer. Nothing is counted twice.",
        )
        self._title(page, "Forget a repository")
        self.forgotten = DropDown(hexpand=True)
        self.forget = button("Forget…", clicked=self._forget)
        page.pack_start(box(self.forgotten, self.forget), False, False, 0)
        text = f"Erases its history and stops following it. {GIVEN_BACK}"
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        self._show_data()

    def _show_data(self):
        size = self.store.path.stat().st_size / 1e6
        days = self.store.value("SELECT count(DISTINCT day) FROM traffic")
        made = opening.copies(self.store.path)
        copied = f"the last one on {words.day(made[0][0])}" if made else "the first one at the next collection"
        lines = [
            f"{words.plural(days, 'day')} of traffic, in {words.path(self.store.path)} ({size:.1f} MB).",
            f"A copy is made every day in {words.path(self.store.path.parent / opening.FOLDER)}, {copied}."
            " It takes the place of the history if this one is ever damaged.",
        ]
        damaged = opening.damaged_files(self.store.path)
        if damaged:
            others = f" and {words.plural(len(damaged) - 1, 'other')}" if damaged[1:] else ""
            lines.append(f"Damaged, kept until you delete it: {words.path(damaged[-1])}{others}.")
        self.about_data.set_text("\n".join(lines))
        known = "SELECT repository FROM counts UNION SELECT repository FROM traffic"
        rows = self.store.rows(f"SELECT id, name FROM repositories WHERE id IN ({known}) ORDER BY name")
        if not changed(self.forgotten, [tuple(row) for row in rows]):
            return
        chosen = self.forgotten.get_active_id()
        self.forgotten.remove_all()
        for row in rows:
            self.forgotten.append(str(row["id"]), row["name"])
        if not chosen or not self.forgotten.set_active_id(chosen):
            self.forgotten.set_active(0)
        self.forget.set_sensitive(self.forgotten.get_active() >= 0)

    def _export(self):
        name = f"github-history-{self.main.today}.zip"
        path = self._choose_path("exports", "Export the history", Gtk.FileChooserAction.SAVE, "Export", name)
        if not path:
            return

        def written(problem):
            if problem:
                say(self, "The history was not exported", words.reason(problem))
            else:
                say(self, "The history was exported", words.path(path))

        self._with_history("Writing the file…", lambda store: exchange.export(store, path), written)

    def _with_history(self, text, action, done):
        """Runs ``action(store)`` without blocking the window, then ``done(result)``: an exception is a result too."""
        self._set_working(text)

        def work():
            store = open_history()  # each thread has its own connection
            try:
                return action(store)
            finally:
                store.close()

        def finished(result):
            self._set_working("")
            done(result)

        in_background(self, work, finished)

    def _set_working(self, text):
        self.working = bool(text)
        self._show_doing(text)
        self.book.set_sensitive(not text)
        self.leave.set_sensitive(not text)

    def _import(self):
        path = self._choose_path("exports", "Import a history", Gtk.FileChooserAction.OPEN, "Open")
        if path:
            self.import_file(path)

    def import_file(self, path):
        """Says what the file would add, then adds it if you agree."""

        def read(found):
            if isinstance(found, Exception):
                say(self, "The file was not imported", words.reason(found))
            elif not found:
                say(self, "Nothing to import", str(found))
            elif self._agree(str(found), "A copy of your history is made before.", "Import"):
                self._with_history("Importing…", lambda store: exchange.merge(store, path), merged)

        def merged(result):
            if isinstance(result, Exception):
                say(self, "The file was not imported", words.reason(result))
                return
            self.choice.fill()
            self._show_data()
            text = f"The copy made before is {words.path(result[1])}"
            rows = [row for row in self.store.repositories() if row["id"] in result[0].received]
            unseen = [row["name"] for row in rows if not config.is_followed(row, self.settings, self.store.login())]
            if unseen and self.settings["ready"]:  # else they are chosen on the page of the first start
                text += f"\nNot followed, so not in the window: {words.names(unseen)}. See Preferences › Repositories."
            say(self, "The history was imported", text)
            self.main.reload()  # last: it may close the preferences

        self._with_history("Reading the file…", lambda store: exchange.preview(store, path), read)

    def _forget(self):
        name, number = self.forgotten.get_active_text(), int(self.forgotten.get_active_id())
        text = f"Its history is erased. {GIVEN_BACK} The copies made before still hold it."
        erased = False
        if not running.is_running():
            if not self._agree(f"Forget {name}?", text, "Forget"):
                return
            with running.collection(patience=0) as erased:  # one may have begun: what it has read would come back
                if erased:
                    self._erase(number)
        if not erased:
            say(self, f"{name} was not forgotten", running.BUSY)
            return
        self.choice.fill()
        self._show_data()
        self.main.settings_changed("repositories")

    def _erase(self, number):
        with self.store.writing():
            facts = self.store.repository(number)
            self.store.forget(number)
            owner = facts["name"].split("/")[0].lower()
            ours = {login.lower() for login in (self.store.login() or "", *self.settings["accounts"])}
            if facts["github_id"] and owner in ours:  # each collection finds it again: it is known, but not followed
                kept = "github_id", "node_id", "name", "private", "fork", "archived", "gone"
                self.store.save_repository({**{key: facts[key] for key in kept}, "choice": 0})

    def _agree(self, title, text, yes):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, text=title, secondary_text=text)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, yes, Gtk.ResponseType.ACCEPT)
        answer = dialog.run()
        dialog.destroy()
        return answer == Gtk.ResponseType.ACCEPT
