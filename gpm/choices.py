"""Sign-in and choice of the repositories, for the first-run page and for the preferences."""

from . import config, environment, launch, signin, words
from .collect import add_by_name, look_at_account
from .github import elsewhere
from .gtk import Gdk, GLib, Gtk, Pango
from .widgets import box, button, clear, in_background, label, say, trying

COMMAND = "gh auth login"
NEW_TOKEN = "https://github.com/settings/tokens/new?scopes=repo,read:org&description=GitHub%20Project%20Monitor"
WITH_CLI = f"The easiest way is GitHub CLI. In a terminal, type “{COMMAND}”, answer its questions, then come back here."
WITHOUT_CLI = (
    "The easiest way is GitHub CLI, a program of GitHub. Install the package “gh” (“github-cli” on some"
    f" distributions) or see cli.github.com, then type “{COMMAND}” in a terminal, answer its questions and come back"
    " here."
)
WITH_TOKEN = (
    "Or paste a token with the rights “repo” and “read:org”. It is kept in the keyring of the desktop, never in a file."
)


class SignInBox(Gtk.Box):
    """Says who is signed in, or how to do it. ``found(account)`` is called after each look."""

    def __init__(self, settings, found):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.settings, self.found = settings, found
        self.state, self.spinner = label(wrap=True, selectable=True, can_focus=False, hexpand=True), Gtk.Spinner()
        self.again = button("Check again", clicked=self.look, valign=Gtk.Align.CENTER)
        self.pack_start(box(self.spinner, self.state, self.again, spacing=8), False, False, 0)
        self.ways = self._make_ways()
        self.pack_start(self.ways, False, False, 0)
        self.connect("map", self._mapped)
        self.looked = False

    def _make_ways(self):
        installed = environment.find_program("gh")
        command = Gtk.Entry(text=COMMAND, editable=False, width_chars=16)
        self.by_terminal = button(
            "Type it for me in a terminal", clicked=self._open_terminal, sensitive=bool(installed)
        )
        self.token = Gtk.Entry(visibility=False, placeholder_text="ghp_…", hexpand=True)
        self.token.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.token.connect("activate", lambda *_: self._keep(self.token.get_text().strip()))
        row = box(
            self.token,
            button("Sign in", clicked=lambda: self._keep(self.token.get_text().strip())),
            Gtk.LinkButton(uri=NEW_TOKEN, label="Create a token"),
        )
        self.by_token = box(label(WITH_TOKEN, wrap=True, margin_top=6), row, vertical=True)
        ways = box(
            label(WITH_CLI if installed else WITHOUT_CLI, wrap=True),
            box(command, button("Copy", clicked=self._copy), self.by_terminal),
            self.by_token,
            vertical=True,
        )
        ways.show_all()
        ways.set_no_show_all(True)
        ways.hide()
        return ways

    def _mapped(self, *_):
        if not self.looked:
            self.looked = True
            window = self.get_toplevel()
            handler = window.connect("notify::is-active", self._came_back)
            self.connect("destroy", lambda *_: window.disconnect(handler))
            self.look()

    def _came_back(self, *_):
        """From a terminal maybe, where GitHub CLI was used."""
        if signin.written() != self.written:
            self.look()

    def look(self):
        self.written = signin.written()
        self.state.set_text("Looking at GitHub…")
        self.again.set_sensitive(False)
        self.spinner.show()
        self.spinner.start()
        in_background(self, lambda: look_at_account(self.settings), self._answered)

    def _answered(self, account):
        self.spinner.stop()
        self.spinner.hide()
        self.again.set_sensitive(True)
        if isinstance(account, Exception):
            self.state.set_text(f"The history cannot be opened. {words.reason(account)}")
            return
        signed_in = f"Signed in as {account.login}, with {account.origin}." if account.login else ""
        lines = signed_in, account.daily, account.missing, account.problem, elsewhere()
        self.state.set_text("\n".join(filter(None, lines)))
        # Only the ways that would be used: a variable comes first, then GitHub CLI, then a token of the keyring
        self.ways.set_visible(not account.login and not account.origin.startswith("the variable"))
        self.by_token.set_visible(account.origin != signin.GITHUB_CLI)
        self.again.set_label("Check again")
        self.found(account)

    @staticmethod
    def _copy():
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(COMMAND, -1)

    def _open_terminal(self):
        home = str(config.Path.home())
        trying(self.get_toplevel(), lambda: launch.open_terminal(home, self.settings, *COMMAND.split()))

    def _keep(self, token):
        self.token.set_text("")
        if not token:
            return
        try:
            signin.keep_in_keyring(token)
        except signin.NoKeyring as reason:
            say(self.get_toplevel(), "The token could not be kept", str(reason))
            return
        self.look()


class AccountChoice(Gtk.Box):
    """A tick for you and for each of your organisations. ``changed(login, followed)`` is called after a click."""

    def __init__(self, settings, changed):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.settings, self.changed = settings, changed

    def show_account(self, account):
        logins = filter(None, [account.login, *account.organisations])
        ticks = {login: self.settings["accounts"].get(login, login == account.login) for login in logins}
        if ticks == {check.login: check.get_active() for check in self.get_children()}:
            return  # one of them may have the keyboard
        clear(self)
        for login, active in ticks.items():
            whose = "Your repositories" if login == account.login else "Those of the organisation"
            check = Gtk.CheckButton(label=f"{whose} ({login})", active=active)
            check.login = login
            check.connect("toggled", self._toggled)
            self.add(check)
        self.show_all()

    def _toggled(self, check):
        self.settings["accounts"][check.login] = check.get_active()
        self.changed(check.login, check.get_active())


class OtherRepository(Gtk.Box):
    """Adds a repository of anyone. ``added()`` is called once it is followed."""

    def __init__(self, added):
        super().__init__(spacing=6)
        self.added = added
        self.entry = Gtk.Entry(placeholder_text="owner/name, or the address of its page", hexpand=True)
        self.entry.get_accessible().set_name("Another repository")
        self.entry.connect("activate", lambda *_: self.add_it())
        self.button = button("Add", clicked=self.add_it)
        self.pack_start(self.entry, True, True, 0)
        self.pack_start(self.button, False, False, 0)

    def add_it(self):
        name = self.entry.get_text()
        self.button.set_sensitive(False)

        def done(result):
            self.button.set_sensitive(True)
            if isinstance(result, Exception):
                say(self.get_toplevel(), "The repository could not be added", str(result))
                return
            self.entry.set_text("")
            self.added()

        in_background(self, lambda: add_by_name(name), done)


class RepositoryChoice(Gtk.ScrolledWindow):
    """The repositories that are known, with a tick for those that are followed."""

    NUMBER, FOLLOWED, NAME, KIND = range(4)

    def __init__(self, store, settings, changed):
        super().__init__(shadow_type=Gtk.ShadowType.IN, hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=150)
        self.store, self.settings, self.changed = store, settings, changed
        self.login = store.login()
        self.model = Gtk.ListStore(int, bool, str, str)
        view = Gtk.TreeView(model=self.model, headers_visible=False, search_column=self.NAME)
        view.get_accessible().set_name("Repositories to follow")
        toggle = Gtk.CellRendererToggle(xpad=6, ypad=4)
        toggle.connect("toggled", lambda _cell, path: self._toggled(self.model[path]))
        view.append_column(Gtk.TreeViewColumn("", toggle, active=self.FOLLOWED))
        name = Gtk.TreeViewColumn("", Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END), text=self.NAME)
        name.set_expand(True)
        view.append_column(name)
        view.append_column(Gtk.TreeViewColumn("", Gtk.CellRendererText(xpad=8, sensitive=False), text=self.KIND))
        view.connect("row-activated", lambda _view, path, _column: self._toggled(self.model[path]))
        self.add(view)
        view.show()
        self.fill()

    def fill(self, login=None):
        """What has not changed is left as it is: the list may be in use."""
        self.login = login or self.login
        repositories, rows = self.store.repositories(), []
        titles = words.titles([row["name"] for row in repositories])
        for row in repositories:
            kinds = [name for name in ("private", "fork", "archived") if row[name]]
            kinds += ["not available"] if row["gone"] else []
            followed = bool(config.is_followed(row, self.settings, self.login))
            rows.append([row["id"], followed, titles[row["name"]], " · ".join(kinds)])
        if [row[self.NUMBER] for row in self.model] == [row[self.NUMBER] for row in rows]:
            for place, row in zip(self.model, rows):
                if list(place) != row:
                    self.model[place.path] = row
            return
        position = self.get_vadjustment().get_value()
        self.model.clear()
        for row in rows:
            self.model.append(row)
        GLib.idle_add(self.get_vadjustment().set_value, position, priority=GLib.PRIORITY_LOW)

    def count(self):
        return sum(row[self.FOLLOWED] for row in self.model)

    def _toggled(self, row):
        row[self.FOLLOWED] = not row[self.FOLLOWED]
        self.store.choose(row[self.NUMBER], row[self.FOLLOWED])
        self.changed()
