"""The page of the first start: sign in, choose the repositories, collect every day."""

import os

from . import NAME, schedule, words
from .choices import AccountChoice, OtherRepository, RepositoryChoice, SignInBox
from .gtk import Gtk
from .widgets import box, button, in_background, label, say, scrolled

WELCOME = (
    "See what needs your attention on GitHub, and how your projects evolve. GitHub shows the visitors of the last"
    " 14 days only: this program keeps them, for years. Everything stays on this computer."
)
DAILY = "Collect the figures every day, even when this window is closed"
NO_DAILY = (
    "This computer has neither systemd nor cron: the figures are collected when this window is open."
    " Open it at least every ten days, since GitHub forgets them after 14 days."
)
FOUND = (
    "Your public repositories are ticked, and new ones will be followed too. Private ones, forks, archived ones and"
    " those of your organisations are up to you, now or later in the preferences."
)
NOTHING_FOUND = "This account has no repository of its own. Tick an organisation or add a repository, now or later."
OTHERS = "Or a repository of someone else: its stars, forks, issues and releases, not its traffic."


class FirstRun(Gtk.Box):
    """``finished()`` is called when everything is chosen."""

    def __init__(self, store, settings, finished):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.settings, self.finished, self.login = settings, finished, ""
        self.sign_in = SignInBox(settings, self._account_found)
        self.accounts = AccountChoice(settings, lambda *_: self.sign_in.look())
        self.choice = RepositoryChoice(store, settings, lambda: None)
        self.choice.set_min_content_height(110)
        self.choice.set_propagate_natural_height(True)  # as long as the page has room for it
        self.other = OtherRepository(self._show_choice)
        self.found = label("Your repositories will be listed here once you are signed in.", dim=True, wrap=True)
        self.choices = box(self.accounts, self.choice, label(OTHERS, dim=True, wrap=True), self.other, vertical=True)
        self.choices.show_all()
        self.choices.set_no_show_all(True)
        self.choices.hide()
        self.daily = Gtk.CheckButton(label=DAILY, active=True)
        self.daily_note = label(dim=True, wrap=True)
        self.start = button("Start", clicked=self._start, suggested=True, sensitive=False)
        page = box(
            label(f"<span size='x-large' weight='bold'>Welcome to {NAME}</span>", markup=True, wrap=True),
            label(WELCOME, wrap=True),
            self._title("1. Sign in to GitHub"),
            self.sign_in,
            self._title("2. Choose your repositories"),
            self.found,
            self.choices,
            self._title("3. Never miss a day"),
            self.daily,
            self.daily_note,
            vertical=True, spacing=8, margin=20, halign=Gtk.Align.CENTER,
        )  # fmt: skip
        self.pack_start(scrolled(page), True, True, 0)
        self.pack_start(Gtk.Separator(), False, False, 0)
        self.pack_start(box(self.start, margin=10, halign=Gtk.Align.CENTER), False, False, 0)
        in_background(self, schedule.state, self._daily_found)

    def look_again(self):
        """After the preferences, where all this may have been changed."""
        self.sign_in.look()
        in_background(self, schedule.state, self._daily_found)

    @staticmethod
    def _title(text):
        return label(f"<b>{text}</b>", markup=True, margin_top=12)

    def _daily_found(self, state):
        """There may already be one: of the old version, or of another copy of the program, which is left as it is."""
        if isinstance(state, schedule.State) and state.mechanism:
            text = f"With {state.mechanism}, at {state.time or schedule.usual_time(self.settings)}."
            if state.foreign:
                folder = words.path(os.path.dirname(state.program))
                text += f" Another copy of the program already does it, in {folder}."
            text = f"{text} {state.elsewhere}".strip()
            self.daily_note.set_text(f"{text} You can change it in the preferences.")
        else:
            self.daily.set_active(False)
            self.daily.set_sensitive(False)
            self.daily_note.set_text(NO_DAILY if isinstance(state, schedule.State) else str(state))

    def _account_found(self, account):
        self.start.set_sensitive(bool(account.login))
        self.choices.set_visible(bool(account.login))
        if account.login:
            self.login = account.login
            self.accounts.show_account(account)
            self._show_choice(account.login)

    def _show_choice(self, login=None):
        self.choice.fill(login)
        several = len(self.choice.model)
        self.choice.set_visible(bool(several))
        self.found.set_text(FOUND if several else NOTHING_FOUND)

    def _start(self):
        try:
            if self.daily.get_active():
                schedule.renew(time=schedule.usual_time(self.settings))
            elif schedule.state().time:  # it was there before, or was begun in the preferences
                schedule.remove()
        except schedule.Impossible as reason:
            say(self.get_toplevel(), "The daily collection could not be set up", str(reason))
        self.settings["accounts"].setdefault(self.login, True)  # they are shown before the end of the first collection
        self.finished()
