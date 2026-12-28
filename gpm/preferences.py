"""The preferences. Each change applies at once."""

from . import exchange, figures, launch, opening, running, schedule, signin, words
from .appearance import THEMES
from .choices import AccountChoice, OtherRepository, RepositoryChoice, SignInBox
from .gtk import Gtk
from .opening import open_history
from .widgets import Progress, box, button, clear, in_background, label, say, scrolled

KINDS = {
    "review": "Someone asks for your review",
    "assigned": "An issue or a pull request is assigned to you",
    "failed": "The tests of a default branch fail",
    "waiting": "An issue, a pull request or a comment from outside waits for an answer",
}
MECHANISMS = {
    schedule.SYSTEMD: "With systemd. If the computer is off at that time, the collection starts when it is on again.",
    schedule.CRON: "With cron. If the computer is off at that time, the window collects when you open it.",
    schedule.NOTHING: "This computer has neither systemd nor cron: the figures are collected when the window is open.",
}
MOST_COLUMNS = 4


class Preferences(Gtk.Dialog):
    """Without a history, since it cannot be opened, only what does not need it is shown."""

    def __init__(self, main, page=""):
        super().__init__(title="Preferences", transient_for=main, destroy_with_parent=True)
        self.main, self.settings, self.store = main, main.settings, main.store
        self.set_default_size(700, 560)
        self.set_border_width(8)
        self.add_button("Close", Gtk.ResponseType.CLOSE)
        self.working = False  # an export or an import must not be interrupted
        self.connect("response", lambda *_: self.working or self.destroy())
        self.connect("delete-event", lambda *_: self.working)
        self.book = Gtk.Notebook()
        self.progress, self.doing = Progress(), label(dim=True)
        pages = {
            "Account": self._account, "Repositories": self._repositories, "Local clones": self._clones,
            "Collection": self._collection, "Notifications": self._notifications, "Appearance": self._appearance,
            "Tools": self._tools, "Data": self._data,
        }  # fmt: skip
        if not self.store:
            pages = {name: pages[name] for name in ("Collection", "Notifications", "Appearance", "Tools")}
        for title, make in pages.items():
            content = box(vertical=True, spacing=8, margin=14)
            make(content)
            whole = title == "Repositories"  # its list has its own bar
            self.book.append_page(content if whole else scrolled(content), Gtk.Label(label=title))
        self.get_content_area().pack_start(self.book, True, True, 0)
        self.get_content_area().pack_start(box(self.doing, self.progress, vertical=True, spacing=4), False, False, 0)
        self.get_content_area().set_spacing(8)
        self.show_all()
        self.show_page(page)

    def show_page(self, title):
        for number, child in enumerate(self.book.get_children()):
            if self.book.get_tab_label_text(child) == title:
                self.book.set_current_page(number)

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
        self._title(page, "Add a repository of someone else")
        text = "Its stars, forks, issues and releases are followed. GitHub shows its traffic to its maintainers only."
        page.pack_start(label(text, dim=True, wrap=True), False, False, 0)
        page.pack_start(OtherRepository(self._other_added), False, False, 0)
        self._title(page, "Followed repositories")
        self.choice = RepositoryChoice(self.store, self.settings, lambda: self.main.settings_changed("repositories"))
        page.pack_start(self.choice, True, True, 0)

    def _account_found(self, account):
        self.accounts.show_account(account)
        self.forget_token.set_visible("keyring" in account.origin)
        self.choice.fill(account.login)

    def _follow_account(self, _login, followed):
        self.choice.fill()
        self.main.settings_changed("accounts")
        if followed:  # its repositories may never have been listed
            self.main.collect_new()

    def _other_added(self):
        self.choice.fill()
        self.main.settings_changed("repositories")
        self.main.collect_new()

    def _forget_token(self):
        try:
            signin.keep_in_keyring("")
        except signin.NoKeyring as reason:
            say(self, "The token could not be removed", str(reason))
        self.forget_token.hide()
        self.sign_in.look()  # shows how to sign in again

    # ------------------------------------------------------------------------ local clones

    def _clones(self, page):
        text = "The clones are looked for in these folders. Those inside another repository are ignored."
        page.pack_start(label(text, wrap=True), False, False, 0)
        self.folders = box(vertical=True)
        page.pack_start(self.folders, False, False, 0)
        self.search_again = button("Search again", clicked=self._search_clones)
        page.pack_start(box(button("Add a folder…", clicked=self._add_folder), self.search_again), False, False, 0)
        self.found = box(vertical=True)
        page.pack_start(self.found, False, False, 0)
        self._show_folders()
        self.show_clones()

    def _show_folders(self):
        clear(self.folders)
        for folder in self.settings["folders"]:
            remove = button("Remove", clicked=lambda folder=folder: self._remove_folder(folder), flat=True)
            line = box(label(words.path(folder), hexpand=True), remove)
            self.folders.add(line)
        if not self.settings["folders"]:
            self.folders.add(label("Your home folder", dim=True))
        self.folders.show_all()

    def _add_folder(self):
        chooser = Gtk.FileChooserNative.new("Add a folder", self, Gtk.FileChooserAction.SELECT_FOLDER, "Add", "Cancel")
        if chooser.run() == Gtk.ResponseType.ACCEPT and chooser.get_filename():
            self._change("folders", sorted({*self.settings["folders"], chooser.get_filename()}))
            self._show_folders()

    def _remove_folder(self, folder):
        self._change("folders", [other for other in self.settings["folders"] if other != folder])
        self._show_folders()

    def _search_clones(self):
        self.search_again.set_sensitive(False)
        self.main.find_clones()

    def show_clones(self):
        """Called by the window each time that it has looked for the clones."""
        self.search_again.set_sensitive(True)
        clear(self.found)
        self._title(self.found, "Clones of the followed repositories")
        grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        actions = self.main.actions
        for row, repository in enumerate(self.main.repositories):
            folders = actions.folders(repository)
            grid.attach(label(repository.name, max_width_chars=34), 0, row, 1, 1)
            if len(folders) > 1:
                choice = Gtk.ComboBoxText(tooltip_text="Several clones: this one is used")
                for folder in folders:
                    choice.append(folder, words.path(folder))
                choice.set_active_id(folders[0])
                choice.connect("changed", lambda c, name=repository.name: self._choose_clone(name, c.get_active_id()))
                grid.attach(choice, 1, row, 1, 1)
            else:
                text = words.path(folders[0]) if folders else "none"
                grid.attach(label(text, dim=not folders, hexpand=True, selectable=True, can_focus=False), 1, row, 1, 1)
        self.found.add(grid)
        self.found.show_all()

    def _choose_clone(self, name, folder):
        self.settings["clones"][name] = folder
        self.main.settings_changed("clones")

    # ------------------------------------------------------------------------ collection

    def _collection(self, page):
        self.daily = Gtk.Switch()
        self.time = Gtk.ComboBoxText()
        for hour in range(24):
            self.time.append(f"{hour:02}:00", f"{hour:02}:00")
        self.mechanism = label(dim=True, wrap=True)
        self.take = button("Use this copy", clicked=self._take_daily, no_show_all=True)
        self._line(page, "Collect every day, even when the window is closed", self.daily)
        self._line(page, "Time", self.time)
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
        self.reading = True
        self.daily.connect("notify::active", lambda *_: self._daily_changed())
        self.time.connect("changed", lambda *_: self._daily_changed())
        in_background(self, schedule.state, self._schedule_read)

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
        lines = [f"Last collection: {words.moment(last)}." if last else "Nothing was collected yet."]
        if run and run["problem"]:
            lines.append(f"The last attempt stopped: {run['problem']}")
        lines.append(figures.health(self.main.repositories, self.main.today))
        return "\n".join(lines)

    def _schedule_read(self, state):
        self.reading = True
        if isinstance(state, schedule.State):
            time = state.time or schedule.DEFAULT_TIME
            if time not in [row[0] for row in self.time.get_model()]:
                self.time.append(time, time)
            self.time.set_active_id(time)
            self.daily.set_active(bool(state.time))
            self.daily.set_sensitive(bool(state.mechanism) and not state.foreign)
            self.time.set_sensitive(bool(state.time) and not state.foreign)
            text = MECHANISMS[state.mechanism]
            if state.time:
                text += f"\nNext one: {words.day(state.next())}, {state.next():%H:%M}."
            if state.broken:
                text = f"It does not work: its program is not there any more ({state.program or 'unknown'})."
            elif state.foreign:
                text += f"\nIt is that of another copy of the program: {words.path(state.program)}"
            elif state.elsewhere:
                text += f"\n{state.elsewhere}"
            self.take.set_label("Repair it" if state.elsewhere else "Use this copy")
            self.take.set_visible(bool(state.broken or state.foreign or state.elsewhere))
            self.mechanism.set_text(text)
        else:
            self.mechanism.set_text(str(state))
        self.reading = False

    def _daily_changed(self):
        if self.reading:
            return
        active, time = self.daily.get_active(), self.time.get_active_id()
        self._change_daily(lambda: schedule.enable(time) if active else schedule.disable())

    def _take_daily(self):
        """That of a copy that is not there any more, that you do not want to use, or that uses other folders."""
        self._change_daily(lambda: schedule.renew(replace=True))

    def _change_daily(self, change):
        def work():
            change()
            return schedule.state()

        def done(state):
            if isinstance(state, Exception):
                say(self, "The daily collection was not changed", str(state))
            self._schedule_read(state)
            self.main.settings_changed("daily")

        in_background(self, work, done)

    # ------------------------------------------------------------------------ notifications, appearance

    def _notifications(self, page):
        switch = Gtk.Switch(active=self.settings["notify"])
        self._line(
            page,
            "Notify me after the daily collection",
            switch,
            "One notification, only if something new needs your attention.",
        )
        kinds = box(vertical=True, spacing=8, margin_start=12)
        for kind, text in KINDS.items():
            active = self.settings["notify_kinds"].get(kind, True)
            self._check(kinds, text, active, lambda active, kind=kind: self._notify(kind, active))
        page.pack_start(kinds, False, False, 0)
        switch.connect("notify::active", lambda *_: self._change("notify", switch.get_active()))
        switch.bind_property("active", kinds, "sensitive", 2)  # also now

    def _notify(self, kind, active):
        self.settings["notify_kinds"][kind] = active
        self.main.settings_changed("notify_kinds")

    def _appearance(self, page):
        self._line(
            page, "Theme", self._combo(THEMES, self.settings["theme"], lambda value: self._change("theme", value))
        )
        self._title(page, "Columns of the list")
        page.pack_start(label(f"Up to {MOST_COLUMNS}.", dim=True), False, False, 0)
        self.columns = {
            key: self._check(page, metric.name, key in self.settings["columns"], lambda _: self._columns_changed())
            for key, metric in figures.METRICS.items()
        }
        self._limit_columns()

    def _columns_changed(self):
        self._change("columns", [key for key, check in self.columns.items() if check.get_active()])
        self._limit_columns()

    def _limit_columns(self):
        full = len(self.settings["columns"]) >= MOST_COLUMNS
        for check in self.columns.values():
            check.set_sensitive(check.get_active() or not full)

    @staticmethod
    def _combo(choices, active, changed):
        combo = Gtk.ComboBoxText()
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
        text = "In a command of your own, {folder} is the folder of the clone."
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
            "Adds an export, or the database of another computer or of version 2.0. Nothing is counted twice.",
        )
        self._title(page, "Forget a repository")
        self.forgotten = Gtk.ComboBoxText(hexpand=True)
        self.forget = button("Forget…", clicked=self._forget)
        page.pack_start(box(self.forgotten, self.forget), False, False, 0)
        text = "Erases its history. If it belongs to a followed account, it is only no longer followed from then on."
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
        self.forgotten.remove_all()
        known = "SELECT repository FROM counts UNION SELECT repository FROM traffic"
        for row in self.store.rows(f"SELECT id, name FROM repositories WHERE id IN ({known}) ORDER BY name"):
            self.forgotten.append(str(row["id"]), row["name"])
        self.forgotten.set_active(0)
        self.forget.set_sensitive(self.forgotten.get_active() >= 0)

    def _export(self):
        chooser = Gtk.FileChooserNative.new("Export the history", self, Gtk.FileChooserAction.SAVE, "Export", "Cancel")
        chooser.set_current_name(f"github-history-{self.main.today}.zip")
        chooser.set_do_overwrite_confirmation(True)
        if chooser.run() != Gtk.ResponseType.ACCEPT:
            return
        path = chooser.get_filename()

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
        self.set_response_sensitive(Gtk.ResponseType.CLOSE, not text)

    def _import(self):
        chooser = Gtk.FileChooserNative.new("Import a history", self, Gtk.FileChooserAction.OPEN, "Open", "Cancel")
        if chooser.run() == Gtk.ResponseType.ACCEPT:
            self.import_file(chooser.get_filename())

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
            say(self, "The history was imported", f"The copy made before is {words.path(result[1])}")
            self.main.reload()  # last: it may close the preferences

        self._with_history("Reading the file…", lambda store: exchange.preview(store, path), read)

    def _forget(self):
        name, number = self.forgotten.get_active_text(), int(self.forgotten.get_active_id())
        text = "Its history is erased, and GitHub cannot give it back. The copies made before still hold it."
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
            if facts["github_id"]:  # it is still known, to be no longer followed
                kept = "github_id", "node_id", "name", "private", "fork", "archived", "gone"
                self.store.save_repository({**{key: facts[key] for key in kept}, "choice": 0})

    def _agree(self, title, text, yes):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, text=title, secondary_text=text)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, yes, Gtk.ResponseType.ACCEPT)
        answer = dialog.run()
        dialog.destroy()
        return answer == Gtk.ResponseType.ACCEPT
