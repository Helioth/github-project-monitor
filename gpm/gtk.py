"""GTK and its companions, in the versions that this program knows."""

import gi

for name, version in {"Gtk": "3.0", "Gdk": "3.0", "PangoCairo": "1.0"}.items():
    gi.require_version(name, version)
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango, PangoCairo  # noqa: E402

# The program is in English. Where people write from right to left, GTK would turn it over, and show “+15%” as “15%+”
Gtk.Widget.set_default_direction(Gtk.TextDirection.LTR)

__all__ = ["GLib", "GObject", "Gdk", "GdkPixbuf", "Gio", "Gtk", "Pango", "PangoCairo"]
