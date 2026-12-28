"""The page of the first start: sign in, choose the repositories, collect every day."""

from . import NAME, schedule
from .choices import RepositoryChoice, SignInBox
from .gtk import Gtk
from .widgets import box, button, in_background, label, say

WELCOME = (
    "See what needs your attention on GitHub, and how your projects evolve. GitHub shows the visitors of the last"
    " 14 days only: this program keeps them, for years. Everything stays on this computer."
)
DAILY = "Collect the figures every day, even when this window is closed"
NO_DAILY = (
    "This computer has neither systemd nor cron: the figures are collected when this window is open."
    " Open it at least every ten days, since GitHub forgets them after 14 days."
)


class FirstRun(Gtk.ScrolledWindow):
    """``finished()`` is called when everything is chosen."""

    def __init__(self, store, settings, finished):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.finished = finished
        self.sign_in = SignInBox(settings, self._account_found)
        self.choice = RepositoryChoice(store, settings, self._refresh)
        self.choice.set_no_show_all(True)
        self.found = label("Your repositories will be listed here once you are signed in.", dim=True, wrap=True)
        self.daily = Gtk.CheckButton(label=DAILY, active=True)
        self.daily_note = label(dim=True, wrap=True)
        self.start = button("Start", clicked=self._start, suggested=True, halign=Gtk.Align.END)
        page = box(
            label(f"<span size='x-large' weight='bold'>Welcome to {NAME}</span>", markup=True, wrap=True),
            label(WELCOME, wrap=True),
            self._title("1. Sign in to GitHub"),
            self.sign_in,
            self._title("2. Choose your repositories"),
            self.found,
            self.choice,
            self._title("3. Never miss a day"),
            self.daily,
            self.daily_note,
            self.start,
            vertical=True, spacing=8, margin=20, halign=Gtk.Align.CENTER,
        )  # fmt: skip
        self.add(page)
        self.signed_in = False
        self._refresh()
        in_background(self, schedule.mechanism, self._mechanism_found)

    @staticmethod
    def _title(text):
        return label(f"<b>{text}</b>", markup=True, margin_top=12)

    def _mechanism_found(self, mechanism):
        if mechanism in (schedule.SYSTEMD, schedule.CRON):
            self.daily_note.set_text(
                f"With {mechanism}, at {schedule.DEFAULT_TIME}. You can change it in the preferences."
            )
        else:
            self.daily.set_active(False)
            self.daily.set_sensitive(False)
            self.daily_note.set_text(NO_DAILY)

    def _account_found(self, account):
        self.signed_in = bool(account.login)
        if self.signed_in:
            self.choice.fill(account.login)
            self.choice.show()
            self.found.set_text(
                "Your public repositories are ticked, and new ones will be followed too. Private ones, forks and"
                " archived ones are up to you."
            )
        self._refresh()

    def _refresh(self):
        self.start.set_sensitive(self.signed_in and self.choice.count() > 0)

    def _start(self):
        if self.daily.get_active():
            try:
                schedule.enable()
            except schedule.Impossible as reason:
                say(self.get_toplevel(), "The daily collection could not be set up", str(reason))
        self.finished()
