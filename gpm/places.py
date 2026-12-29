"""Where each window was, and how large: it comes back there at the next start."""

from .gtk import Gdk, GLib

SMALLEST = 400, 300  # pixels: nobody chose less
SEEN = 100, 30  # pixels of the top of a window that must be on a screen, to take it with the mouse
TITLE = 100  # pixels: no title bar is higher
SOON = 300  # milliseconds after the last change


def screen(x=None, y=None):
    """What the desktop leaves free on the screen that is the nearest to this point, or on the main one."""
    display = Gdk.Display.get_default()
    if x is None:
        return (display.get_primary_monitor() or display.get_monitor(0)).get_workarea()
    return display.get_monitor_at_point(x, y).get_workarea()


def can_be_placed():
    """Only with X11. Wayland does not tell a program where its windows are: the desktop places them."""
    return "X11" in Gdk.Display.get_default().__gtype__.name


def keep(kept, **values):
    """Only what is not usual is written: None is not."""
    for name, value in values.items():
        if value is None:
            kept.pop(name, None)
        else:
            kept[name] = value


class Place:
    """The size and the place of a window, given to it before it is shown, then kept in the settings under its name.

    Its ``usual`` size is used until another one is chosen, and not written: it may be another one the next time. In
    the same way, the desktop goes on placing a window that nobody moved, unless ``always``.
    """

    def __init__(self, window, name, layout, save, usual, sized=True, always=False):
        self.window, self.name, self.layout, self.save = window, name, layout, save
        self.sized, self.always = sized, always
        x, y, width, height = (layout.get(self._key(what)) for what in ("x", "y", "width", "height"))
        chosen = (width or 0) >= SMALLEST[0] and (height or 0) >= SMALLEST[1]
        self.asked = can_be_placed() and None not in (x, y)
        area = screen(x + (width if chosen else usual[0]) // 2, y) if self.asked else screen()
        self.usual = min(usual[0], area.width * 9 // 10), min(usual[1], area.height * 9 // 10)
        self.size = (min(width, area.width), min(height, area.height)) if chosen else self.usual
        if sized:
            window.set_default_size(*self.size)
        self.asked = self.asked and (
            area.x - self.size[0] + SEEN[0] <= x <= area.x + area.width - SEEN[0]
            and area.y - SEEN[1] < y <= area.y + area.height - SEEN[1]
        )
        if self.asked:
            y = max(y, area.y)  # some desktops give it back a little too high, once it is not maximized any more
            window.move(x, y)
        self.maximized = self.returning = bool(layout.get(self._key("maximized")))
        if self.maximized:
            window.maximize()
        self.where = (x, y) if self.asked else None  # when it is not maximized, like the size
        self.first, self.moved = None, False
        self.now, self.timer = None, 0  # what was seen and is not written yet
        for change in ("configure-event", "window-state-event"):  # it was moved, resized, maximized
            window.connect(change, lambda *_: GLib.idle_add(self._note) and False)
        window.connect("destroy", lambda _: self._write())

    def _key(self, what):
        return f"{self.name} {what}".strip()

    def _note(self):
        """While it is open: nothing can be asked of a window that is being closed.

        It is read a little later only: some desktops make it larger before they say that it is maximized. But not at
        the end only: the session may end before.
        """
        if self.window.get_mapped():
            window, whole = self.window, Gdk.WindowState.FULLSCREEN
            seen = window.is_maximized(), tuple(window.get_position()), tuple(window.get_size())
            self.now = None if window.get_window().get_state() & whole else seen
            self._stop()
            self.timer = GLib.timeout_add(SOON, self._write)

    def _stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0

    def _write(self):
        self._stop()
        if not self.now:
            return
        (self.maximized, (x, y), size), self.now = self.now, None
        if not self.maximized:
            if self.returning and size[0] == self.size[0] and 0 < self.size[1] - size[1] < TITLE:
                size = self.size  # GNOME with X11 has taken the height of its title bar from it
                self.window.resize(*size)
            self.where, self.size, self.returning = (x, y), size, False
        elif self.where:
            area = screen(x + size[0] // 2, y + size[1] // 2)
            if not area.equal(screen(self.where[0] + self.size[0] // 2, self.where[1])):  # maximized on another screen
                self.where = area.x, area.y
        self.first = self.first or self.where  # where the desktop put it, which may not be exactly what was asked
        self.moved = self.moved or self.where != self.first
        values = {"maximized": 1 if self.maximized else None}
        if self.sized:
            values["width"], values["height"] = (None, None) if self.size == self.usual else self.size
        if self.where and can_be_placed() and (self.moved or (self.always and not self.asked)):
            values["x"], values["y"] = self.where
        keep(self.layout, **{self._key(what): value for what, value in values.items()})
        self.save()
