"""What the program is, and whether it is up to date."""

from . import NAME, PAGE, VERSION, update
from .gtk import GdkPixbuf, GLib, Gtk
from .places import Place
from .widgets import ICON, in_background, scrolled

TEXT = (
    "What needs your attention on GitHub, and how your projects evolve, for years. Everything stays on this computer.\n"
    "By Helioth. Free software, MIT licence."
)


class AboutDialog(Gtk.Dialog):
    """Looks for an update as soon as it opens, then proposes to install it, then to restart.

    The window is never blocked.
    """

    INSTALL, RESTART = 1, 2

    def __init__(self, main, restart):
        super().__init__(title="About", transient_for=main, modal=True, destroy_with_parent=True)
        self.place = Place(self, "about", main.settings["layout"], main.keep_settings, (520, 480), sized=False)
        self.restart = restart
        self.installing = False
        self.set_default_size(520, -1)
        self.add_buttons("Close", Gtk.ResponseType.CLOSE, "Update now", self.INSTALL, "Restart now", self.RESTART)
        self.actions = {
            name: self.get_widget_for_response(answer)
            for name, answer in (("install", self.INSTALL), ("restart", self.RESTART))
        }
        try:
            logo = Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(str(ICON), 80, 80))
        except GLib.Error:  # a system that cannot read SVG pictures
            logo = Gtk.Image.new_from_icon_name("utilities-system-monitor", Gtk.IconSize.DIALOG)
        name = Gtk.Label(justify=Gtk.Justification.CENTER)
        name.set_markup(f"<span size='x-large' weight='bold'>{NAME}</span>\nVersion {VERSION}")
        self.text, self.detail = self._paragraph(TEXT), self._paragraph("")
        self.page = Gtk.LinkButton(uri=PAGE, label="Project page on GitHub", halign=Gtk.Align.CENTER)
        self.spinner, self.headline = Gtk.Spinner(), Gtk.Label(wrap=True)
        self.notes = Gtk.Box()
        area = self.get_content_area()
        area.set_border_width(16)
        area.set_spacing(10)
        for widget in (logo, name, self.text, self.page, Gtk.Separator(), self.spinner, self.headline, self.detail):
            area.pack_start(widget, False, False, 0)
        area.pack_start(self.notes, True, True, 0)
        for action in self.actions.values():
            action.get_style_context().add_class("suggested-action")
            action.set_no_show_all(True)
        self.connect("response", self._answered)
        self.connect("delete-event", lambda *_: self.installing)
        self.show_all()
        self.get_widget_for_response(Gtk.ResponseType.CLOSE).grab_focus()
        self._work("Looking for an update on GitHub…", update.check)

    @staticmethod
    def _paragraph(text):
        return Gtk.Label(
            label=text, wrap=True, selectable=True, can_focus=False, width_chars=60, max_width_chars=60,
            justify=Gtk.Justification.CENTER,
        )  # fmt: skip

    def _work(self, text, action):
        self._show(update.Outcome(text, ""))
        self.spinner.show()
        self.spinner.start()
        in_background(self, action, self._done)

    def _done(self, outcome):
        self.installing = False
        if isinstance(outcome, Exception):
            outcome = update.Outcome("Could not check for updates", str(outcome))
        self.spinner.stop()
        self.spinner.hide()
        self._show(outcome)
        if not self.get_focus():  # “Update now” had the keyboard, and is not shown any more
            shown = [action for action in self.actions.values() if action.get_visible()]
            (shown or [self.get_widget_for_response(Gtk.ResponseType.CLOSE)])[0].grab_focus()

    def _show(self, outcome):
        self.headline.set_markup(f"<b>{GLib.markup_escape_text(outcome.title)}</b>")
        self.detail.set_text(outcome.detail)
        self.detail.set_visible(bool(outcome.detail))
        for child in self.notes.get_children():
            child.destroy()
        if outcome.notes:
            notes = Gtk.Label(label=outcome.notes, wrap=True, xalign=0, yalign=0, selectable=True, margin=8)
            scroll = scrolled(notes, shadow_type=Gtk.ShadowType.IN)
            scroll.set_size_request(-1, 200)
            self.notes.pack_start(scroll, True, True, 0)
            self.notes.show_all()
        for widget in (self.text, self.page):  # what is new takes their place, to fit in a small screen
            widget.set_visible(not outcome.notes)
        self.set_response_sensitive(Gtk.ResponseType.CLOSE, not self.installing)
        for name, action in self.actions.items():
            action.set_visible(name == outcome.action)
        self.resize(520, 1)  # back to the height that the text needs

    def _answered(self, _dialog, answer):
        if self.installing:
            return
        if answer == self.INSTALL:
            self.installing = True
            self._work("Installing the update…", update.install)
            return
        self.destroy()
        if answer == self.RESTART:
            self.restart()
