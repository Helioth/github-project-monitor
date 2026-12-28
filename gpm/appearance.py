"""Light or dark: the choice of the user, or that of the desktop."""

import contextlib
import os
import re
from pathlib import Path

from .gtk import Gdk, Gio, GLib, GObject, Gtk

THEMES = {"system": "Follow system", "light": "Light", "dark": "Dark"}
PORTAL = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
READER = "org.freedesktop.portal.Settings"
KEY = "org.freedesktop.appearance", "color-scheme"


def is_dark(widget):
    """Whether a widget is drawn with light letters."""
    ink = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
    return 0.3 * ink.red + 0.59 * ink.green + 0.11 * ink.blue > 0.5


def _installed(theme):
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    folders = [Path.home() / ".themes", Path(base) / "themes"]
    folders += [Path(folder) / "themes" for folder in GLib.get_system_data_dirs()]
    return any((folder / theme / "gtk-3.0" / "gtk.css").exists() for folder in folders)


def _of_the_desktop():
    """The name of its theme, also while the program has another one; None if it does not tell."""
    name = GObject.Value(str)
    Gdk.Screen.get_default().get_setting("gtk-theme-name", name)
    return name.get_string()


class Appearance:
    """Applies a theme to the whole program, and follows the desktop when asked to."""

    def __init__(self, choice="system"):
        self.settings = Gtk.Settings.get_default()
        self.probe = Gtk.OffscreenWindow()  # tells how the theme draws
        self.desktop = 0  # what the desktop asks for: 1 is dark, 2 is light, 0 is nothing
        self.coming = False
        self.apply(choice)
        self.settings.connect("notify::gtk-theme-name", self._changed)
        Gio.bus_get(Gio.BusType.SESSION, None, self._connected)

    def apply(self, choice):
        self.choice, self.named = choice, _of_the_desktop()
        self.applying = True
        self.settings.reset_property("gtk-theme-name")
        self.settings.reset_property("gtk-application-prefer-dark-theme")
        if choice == "dark" or choice == "system" and self.desktop == 1:
            self._darken()
        elif choice == "light":
            self._lighten()
        self.applying = False

    def _darken(self):
        """The dark variant of the theme of the desktop, or else that of GTK."""
        if not is_dark(self.probe):
            self.settings.props.gtk_application_prefer_dark_theme = True
        if not is_dark(self.probe):
            self.settings.props.gtk_theme_name = "Adwaita"

    def _lighten(self):
        """The same theme without “-Dark” in its name, or else that of GTK."""
        if is_dark(self.probe):
            self.settings.props.gtk_application_prefer_dark_theme = False
        if is_dark(self.probe):
            theme = re.sub(r"-dark(er)?(?=-|$)", "", self.settings.props.gtk_theme_name, flags=re.I)
            self.settings.props.gtk_theme_name = theme if _installed(theme) else "Adwaita"
        if is_dark(self.probe):
            self.settings.props.gtk_theme_name = "Adwaita"

    def _changed(self, *_):
        """Another theme was chosen for the desktop. It is applied once this signal is over.

        GTK sends a signal again, without end, if what it tells is changed by who receives it.
        """
        if not self.applying and not self.coming:
            self.coming = True
            GLib.idle_add(self._follow, priority=GLib.PRIORITY_DEFAULT)  # before anything is drawn

    def _follow(self):
        self.coming = False
        self.apply(self.choice)

    def look(self):
        """GTK does not tell the changes while the program has a theme of its own: called when the window is used."""
        if _of_the_desktop() != self.named:
            self._changed()

    # ------------------------------------------------------------------ choice of the desktop

    def _connected(self, _source, result):
        try:
            self.bus = Gio.bus_get_finish(result)
        except GLib.Error:
            return  # no desktop to follow: the theme of GTK remains
        self.bus.signal_subscribe(
            PORTAL[0], READER, "SettingChanged", PORTAL[1], KEY[0], Gio.DBusSignalFlags.NONE,
            lambda *call: self._asked(call[5].unpack()[2]) if call[5].unpack()[1] == KEY[1] else None,
        )  # fmt: skip
        self.bus.call(
            *PORTAL, READER, "Read", GLib.Variant("(ss)", KEY), None,
            Gio.DBusCallFlags.NONE, 3000, None, self._read,
        )  # fmt: skip

    def _read(self, bus, result):
        with contextlib.suppress(GLib.Error):  # this desktop does not tell
            self._asked(bus.call_finish(result).unpack()[0])

    def _asked(self, value):
        if value != self.desktop:
            self.desktop = value
            self.apply(self.choice)
