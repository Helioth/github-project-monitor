"""Light, dark and the themes of the desktop, on the real window. Needs a display: see run_tests.sh."""

import contextlib
import faulthandler
import os
import time
import unittest
from collections import Counter

import gi
from windows import APPLICATION, DESKTOP, Windows, pixels, settle, setUpModule, wait  # noqa: F401
from xsettings import Manager

from gpm.appearance import is_dark
from gpm.gtk import Gdk, GLib, Gtk

try:
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11

    X11 = isinstance(Gdk.Display.get_default(), GdkX11.X11Display)
except (ImportError, ValueError):
    X11 = False
THEME = """@import url("resource:///org/gtk/libgtk/theme/Adwaita/gtk-contained{variant}.css");
@define-color theme_selected_bg_color {accent};
treeview.view:selected, treeview.view:selected:focus {{ background-color: {accent}; }}
"""


class Themes(Windows):
    def test_choice(self):
        self.history(1, 30)
        window = self.open()
        for theme in ("dark", "light"):
            window.settings["theme"] = theme
            window.settings_changed("theme")
            settle(0.05)
            self.assertIs(is_dark(window), theme == "dark")

    @unittest.skipUnless(DESKTOP, "there is no bus")
    def test_follows_the_desktop_while_running(self):
        self.history(3, 60)
        window = self.open()
        DESKTOP.ask_for(DESKTOP.DARK)
        self.assertTrue(is_dark(window))
        self.picture(window, "theme-dark")
        DESKTOP.ask_for(DESKTOP.LIGHT)
        self.assertFalse(is_dark(window))
        self.picture(window, "theme-light")


@unittest.skipUnless(X11, "the desktop tells its theme in another way")
class ThemesOfTheDesktop(Windows):
    """Another theme is chosen in the settings of the desktop while the window is open: I3, it froze for ever."""

    def setUp(self):
        super().setUp()
        faulthandler.dump_traceback_later(60, exit=True)  # a window that never answers would never end the test
        self.addCleanup(faulthandler.cancel_dump_traceback_later)
        for name, accent, files in (
            ("Test-Blue", "#2050d0", {"gtk": "", "gtk-dark": "-dark"}),
            ("Test-Red", "#c02020", {"gtk": ""}),
            ("Test-Red-Dark", "#c02020", {"gtk": "-dark"}),
        ):
            folder = self.folder / "share" / "themes" / name / "gtk-3.0"
            folder.mkdir(parents=True)
            for file, variant in files.items():
                (folder / f"{file}.css").write_text(THEME.format(variant=variant, accent=accent))
        (self.folder / ".themes").symlink_to(self.folder / "share" / "themes")
        os.environ["GTK_DATA_PREFIX"] = str(self.folder)  # GTK keeps the home folder that it found first
        self.desktop = Manager("Test-Blue")
        self.addCleanup(lambda: (self.desktop.choose("Adwaita"), settle(), self.desktop.close()))

    def shown(self, window):
        """Dark or light, and the accent of the chart, of the list and of the bar, as they are drawn."""
        accents = set()
        for widget in (window.panel.chart, window.list.numbers, window.progress.bar):
            counted = Counter(colour for colour in pixels(widget, 11) if max(colour) - min(colour) > 60)
            red, _green, blue = max(counted, key=counted.get)
            accents.add("blue" if blue > red else "red")
        return ("dark" if is_dark(window) else "light", *accents)

    def wait_for(self, window, choice, expected):
        """The user comes back to the window, unless it follows the desktop: GTK may not tell the change before."""

        def arrived():
            if choice != "system":
                window.notify("is-active")
            return self.shown(window) == expected

        with contextlib.suppress(AssertionError):
            wait(arrived, 10)
        settle(0.1)  # and it stays so

    def follow(self, choice, *steps):
        """Each step is the theme chosen, or several one after the other, then what the window must look like."""
        self.settings["theme"] = choice
        self.history(3, 60)
        window = self.open()
        window.progress.show_share("Reading", 0.5)
        applied, apply = [], APPLICATION.appearance.apply
        self.replace(APPLICATION.appearance, "apply", lambda value: (applied.append(value), apply(value)))
        for themes, *expected in steps:
            with self.subTest(choice, themes=themes):
                applied.clear()
                for theme in themes.split():
                    self.desktop.choose(theme)
                self.wait_for(window, choice, tuple(expected))
                self.assertEqual(self.shown(window), tuple(expected))
                self.assertLessEqual(len(applied), 1)
        settle(0.5)
        self.assertLess(self.idle(), 0.1)

    @staticmethod
    def idle():
        """The share of a processor that the program takes when nothing happens."""
        GLib.timeout_add(500, Gtk.main_quit)
        before = time.process_time()
        Gtk.main()
        return (time.process_time() - before) / 0.5

    def test_like_the_desktop(self):
        self.follow(
            "system",
            ("Test-Blue", "light", "blue"),
            ("Test-Red-Dark", "dark", "red"),
            ("Test-Red-Dark", "dark", "red"),
            ("Test-Red", "light", "red"),
            ("Test-Blue", "light", "blue"),
            ("Test-Red Test-Blue Test-Red-Dark", "dark", "red"),
        )

    def test_always_light(self):
        self.follow(
            "light",
            ("Test-Blue", "light", "blue"),
            ("Test-Red-Dark", "light", "red"),  # it is Test-Red that is used
            ("Test-Red-Dark", "light", "red"),
            ("Test-Blue", "light", "blue"),
            ("Test-Red", "light", "red"),
        )

    def test_always_dark(self):
        self.follow(
            "dark",
            ("Test-Blue", "dark", "blue"),
            ("Test-Red", "dark", "blue"),  # it has no dark variant: Adwaita is used
            ("Test-Red-Dark", "dark", "red"),
            ("Test-Red-Dark", "dark", "red"),
            ("Test-Blue", "dark", "blue"),
        )
