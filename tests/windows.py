"""What the tests of the window share: the real window, an invented GitHub and an invented desktop."""

import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import cairo
import invented
from fake_github import FakeGitHub
from helpers import BUS, ROOT, TestCase

from gpm import actions, config, github, help_view, widgets
from gpm import window as module
from gpm.appearance import KEY, PORTAL, READER
from gpm.gtk import Gdk, Gio, GLib, Gtk
from gpm.opening import open_history
from gpm.store import stamp, utc_now

APPLICATION = module.Application()
APPLICATION.register(None)
PICTURES = os.environ.get("PICTURES")
PORTAL_INTERFACE = f"""<node><interface name="{READER}">
<method name="Read"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<signal name="SettingChanged"><arg type="s"/><arg type="s"/><arg type="v"/></signal></interface></node>"""


class Desktop:
    """A desktop that asks for a dark appearance, then for what the tests decide."""

    DARK, LIGHT = 1, 2

    def __init__(self):
        self.scheme = self.DARK
        self.connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        interface = Gio.DBusNodeInfo.new_for_xml(PORTAL_INTERFACE).interfaces[0]
        self.connection.register_object(PORTAL[1], interface, self._answer, None, None)
        Gio.bus_own_name_on_connection(self.connection, PORTAL[0], 0, None, None)

    def _answer(self, _connection, _sender, _path, _interface, _method, _parameters, invocation):
        invocation.return_value(GLib.Variant("(v)", (GLib.Variant("v", GLib.Variant("u", self.scheme)),)))

    def ask_for(self, scheme):
        self.scheme = scheme
        change = GLib.Variant("(ssv)", (*KEY, GLib.Variant("u", scheme)))
        self.connection.emit_signal(None, PORTAL[1], READER, "SettingChanged", change)
        wait(lambda: APPLICATION.appearance.desktop == scheme)


def wait(condition, limit=20):
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "nothing happens any more"
        Gtk.main_iteration() if Gtk.events_pending() else time.sleep(0.002)


def settle(seconds=0.15):
    """Then until nothing is left to do, which takes longer on a busy computer; not for ever, if something moves."""
    end = time.monotonic() + seconds
    wait(lambda: time.monotonic() > (end + 2 if Gtk.events_pending() else end))


def resize(window, width, height):
    """And waits until it has this size, or its smallest one: not at once on a busy computer."""
    window.resize(width, height)

    def done():
        least = window.get_preferred_size()[0]
        return window.get_mapped() and window.get_size() == (max(width, least.width), max(height, least.height))

    wait(done)
    settle()


def every(widget, kind):
    """All the widgets of a kind inside another one."""
    found = [widget] if isinstance(widget, kind) else []
    children = widget.get_children() if isinstance(widget, Gtk.Container) else []
    return found + [one for child in children for one in every(child, kind)]


def wheel(choices):
    """A notch of the wheel over a list of choices, whose button is the one that the pointer meets."""
    parts = [choices]
    while not isinstance(parts[-1], Gtk.ToggleButton):
        part = parts.pop()
        if isinstance(part, Gtk.Container):
            part.forall(parts.append)
    event = Gdk.Event.new(Gdk.EventType.SCROLL)
    event.window, event.direction = parts[-1].get_event_window(), Gdk.ScrollDirection.DOWN
    event.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
    Gtk.main_do_event(event)
    settle(0.05)


def scroll(area):
    """A notch of the wheel over what a bar moves. Returns where the bar is then."""
    event = Gdk.Event.new(Gdk.EventType.SCROLL)
    event.window, event.direction = area.get_child().get_window(), Gdk.ScrollDirection.DOWN
    event.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
    Gtk.main_do_event(event)
    settle(0.05)
    return area.get_vadjustment().get_value()


def find_button(widget, text):
    return next(
        b for b in every(widget, Gtk.Button) if b.get_visible() and text in (b.get_label(), b.get_tooltip_text())
    )


def pixels(widget, step=1):
    """The colours of a widget, line after line, or one in ``step``, at the end of the next frame."""
    drawn = []

    def draw(*_):  # at this moment everything has its place, without which GTK draws nothing
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, widget.get_allocated_width(), widget.get_allocated_height())
        widget.draw(cairo.Context(surface))
        surface.flush()
        drawn.append(bytes(surface.get_data()))

    clock = widget.get_frame_clock()
    handler = clock.connect("after-paint", draw)
    clock.request_phase(Gdk.FrameClockPhase.PAINT)
    wait(lambda: drawn)
    clock.disconnect(handler)
    return list(zip(*(drawn[-1][part :: 4 * step] for part in (2, 1, 0))))


def dialogs():
    return [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.Dialog) and w.get_visible()]


DESKTOP = Desktop() if BUS else None  # without a bus, the desktop cannot be followed


def setUpModule():
    """The desktop is dark when the program starts: this is read, then followed."""
    APPLICATION.show_theme("system")
    if DESKTOP and DESKTOP.scheme == DESKTOP.DARK:  # not again for the next file of tests
        wait(lambda: APPLICATION.appearance.desktop == DESKTOP.DARK)
        DESKTOP.ask_for(DESKTOP.LIGHT)


class Windows(TestCase):
    def setUp(self):
        super().setUp()
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = BUS or os.environ["DBUS_SESSION_BUS_ADDRESS"]
        self.replace(config, "PROGRAM", ROOT)
        # What a window still asks when it is closed would write in the folder of the test while this one is removed
        self.threads = []
        self.addCleanup(lambda: [thread.join(20) for thread in self.threads])
        self.replace(widgets, "threading", SimpleNamespace(Thread=self.thread))
        self.fake = FakeGitHub(now=stamp(utc_now()))
        self.addCleanup(self.fake.close)
        os.environ["GPM_GITHUB_API"] = self.fake.address
        self.replace(github, "API", self.fake.address)
        self.replace(sys, "excepthook", lambda *error: (errors.append(error), sys.__excepthook__(*error)))
        errors = []  # those of the callbacks, which GTK does not pass on
        self.addCleanup(lambda: self.assertEqual(errors, []))
        self.opened = []
        for owner in (module, actions, help_view, widgets):
            self.replace(owner, "open_page", lambda _widget, address: self.opened.append(address))
        self.settings = config.load()
        self.settings.update(ready=True, remind_daily=False)

    def thread(self, **given):
        self.threads.append(threading.Thread(**given))
        return self.threads[-1]

    def history(self, *arguments, **options):
        store = open_history()
        invented.fill(store, *arguments, **options)
        store.close()

    def open(self, width=1100, height=720):
        """The window, of this size or, with 0, of the one that it chooses."""
        config.save(self.settings)
        APPLICATION.restart, APPLICATION.window = False, None
        APPLICATION.activate()
        window = APPLICATION.window
        self.addCleanup(lambda: window.destroy() if window.get_window() else None)
        if width:
            resize(window, width, height)
        else:
            wait(window.get_mapped)
            settle()
        return window

    def picture(self, widget, name):
        if PICTURES:
            settle()
            surface = widget.get_window()
            pixels = Gdk.pixbuf_get_from_window(surface, 0, 0, surface.get_width(), surface.get_height())
            pixels.savev(str(Path(PICTURES, f"{name}.png")), "png", [], [])

    def said(self):
        """The last message, which is closed."""
        wait(lambda: any(isinstance(dialog, Gtk.MessageDialog) for dialog in dialogs()))
        dialog = next(dialog for dialog in dialogs() if isinstance(dialog, Gtk.MessageDialog))
        text = f"{dialog.props.text}\n{dialog.props.secondary_text}"
        dialog.response(Gtk.ResponseType.CLOSE)
        settle(0.02)
        return text
