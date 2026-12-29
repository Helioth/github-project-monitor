"""Small pieces shared by the windows."""

import threading
from pathlib import Path

from . import launch, scale, words
from .gtk import Gdk, GLib, Gtk, Pango

ICON = Path(__file__).resolve().parent.parent / "assets" / "github-project-monitor.svg"
WIDE = 80  # characters in a line, to read easily
DEFAULT_ACCENT = 0.21, 0.52, 0.89
escape = GLib.markup_escape_text


STYLE = b"""
button.compact { padding: 1px 8px; min-height: 22px; }
button.tile { padding: 3px 5px; min-width: 0; }
flowboxchild.tile { padding: 0; }
treeview.names header button { border-right-style: solid; }
paned.split > separator { background-color: alpha(@theme_fg_color, 0.1); }
paned.split > separator:hover { background-color: alpha(@theme_fg_color, 0.3); }
/* Not drawn: they only make GTK tell the bar that these colours of the theme changed (see Progress) */
progressbar.thin { border-color: @theme_bg_color; outline-color: @theme_selected_bg_color; }
progressbar.thin trough, progressbar.thin progress { min-height: 6px; margin: 0; border-width: 0; border-radius: 0; }
"""
PROGRESS = """
progressbar trough {{ background: {}; }}
progressbar progress {{ background: {}; }}
"""


def add_style():
    """Lists and figures take no more room than needed. What is dragged and where the names of the list end are seen."""
    style = Gtk.CssProvider()
    style.load_from_data(STYLE)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def rgb(colour):
    return colour.red, colour.green, colour.blue


def colours(widget, behind, state=Gtk.StateFlags.NORMAL):
    """Those of the theme: its text, its background of this name, and its accent, made visible on this background."""
    style = widget.get_style_context()
    ink = rgb(style.get_color(state))
    found, colour = style.lookup_color(behind)
    background = rgb(colour) if found else (1, 1, 1) if scale.luminance(ink) < 0.5 else (0.15, 0.15, 0.15)
    found, colour = style.lookup_color("theme_selected_bg_color")
    return ink, background, scale.readable(rgb(colour) if found else DEFAULT_ACCENT, background, ink)


def label(text="", dim=False, markup=False, **properties):
    """A text on the left. Without wrapping it is cut with “…” rather than widening the window."""
    properties.setdefault("xalign", 0)
    if properties.get("wrap"):
        properties.setdefault("max_width_chars", WIDE)
    else:
        properties.setdefault("ellipsize", Pango.EllipsizeMode.END)
        properties.setdefault("single_line_mode", True)  # a text of GitHub may hold several
    widget = Gtk.Label(**properties)
    if dim:
        widget.get_style_context().add_class("dim-label")
    if markup:
        widget.set_markup(text)
    else:
        widget.set_text(text)
    return widget


def age(moment):
    """How long ago it was. See tell_ages()."""
    widget = label(words.ago(moment), dim=True, tooltip_text=words.moment(moment))
    widget.moment = moment
    return widget


def tell_ages(grid):
    """They change while the window stays open. The lines stay in their place, for who is about to click on one."""
    for widget in grid.get_children():
        if hasattr(widget, "moment"):
            widget.set_text(words.ago(widget.moment))


def button(text="", icon="", clicked=None, help="", flat=False, suggested=False, **properties):
    widget = Gtk.Button(**properties)
    if icon:
        widget.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        widget.set_always_show_image(True)
    if text:
        widget.set_label(text)
    if help:
        widget.set_tooltip_text(help)
        widget.get_accessible().set_name(text or help)
    if flat:
        widget.set_relief(Gtk.ReliefStyle.NONE)
        widget.get_style_context().add_class("compact")
    if suggested:
        widget.get_style_context().add_class("suggested-action")
    if clicked:
        widget.connect("clicked", lambda *_: clicked())
    return widget


def box(*children, vertical=False, spacing=6, **properties):
    widget = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing, **properties
    )
    for child in children:  # those with hexpand or vexpand share the space that is left
        widget.pack_start(child, False, True, 0)
    return widget


class Progress(Gtk.Box):
    """A thin bar in the colours of the theme. Its room is always kept, so that nothing moves around it."""

    def __init__(self):
        super().__init__(height_request=6)
        self.bar = Gtk.ProgressBar(pulse_step=0.02, no_show_all=True)
        self.bar.get_style_context().add_class("thin")
        self.style, self.drawn = Gtk.CssProvider(), None
        self.bar.get_style_context().add_provider(self.style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.bar.connect("style-updated", lambda *_: self._choose_colours())
        self.pack_start(self.bar, True, True, 0)
        self.pulsing, self.timer = False, 0  # it moves the bar while its share is not known, or hides it
        self.connect("destroy", lambda *_: self._wait(0))

    def show_share(self, text, share=None):
        """What is going on, for a screen reader too."""
        self.bar.get_accessible().set_name(text)
        self.bar.show()
        if share is not None:
            self._wait(0)
            self.bar.set_fraction(share)
        elif not self.pulsing:
            self._wait(40, lambda: self.bar.pulse() or GLib.SOURCE_CONTINUE)
        self.pulsing = share is None

    def stop(self, complete=False):
        """What reached its end is shown so for a moment."""
        self.pulsing = False
        self._wait(0)
        if complete:
            self.bar.set_fraction(1)
            self._wait(400, self.stop)
        else:
            self.bar.hide()

    def _choose_colours(self):
        """The accent of a dark theme is often too dark for a thin line: it is the one of the chart."""
        ink, background, accent = colours(self.bar, "theme_bg_color")
        trough = scale.mixed(background, (0, 0, 0), 0.05)
        drawn = trough, scale.readable(accent, trough, ink)
        if drawn != self.drawn:  # changing them calls this again
            self.drawn = drawn
            parts = [f"rgb({','.join(str(round(part * 255)) for part in colour)})" for colour in drawn]
            self.style.load_from_data(PROGRESS.format(*parts).encode())

    def _wait(self, delay, action=None):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(delay, action) if delay else 0


def scrolled(child, **properties):
    properties.setdefault("hscrollbar_policy", Gtk.PolicyType.NEVER)
    widget = Gtk.ScrolledWindow(**properties)
    widget.add(child)
    return widget


class DropDown(Gtk.ComboBoxText):
    """A list of choices. The wheel scrolls the page where it is, and never chooses: nobody has clicked."""

    def do_scroll_event(self, _event):
        return False


class Split(Gtk.Paned):
    """Two parts and a line to drag between them. When the window changes, the ``kept`` one keeps its size.

    This size is ``usual(length)``, for so many pixels in all, until the line is dragged. Then it is ``size``.
    """

    def __init__(self, first, second, kept, usual, size=0, vertical=False):
        orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
        super().__init__(orientation=orientation, wide_handle=True)
        self.get_style_context().add_class("split")
        self.usual, self.size, self.vertical, self.kept_first = usual, size, vertical, kept is first
        self.pack1(first, resize=False, shrink=False)  # GTK then leaves the line where it is put
        self.pack2(second, resize=True, shrink=False)
        # The Tab key: GTK would begin with the smallest part. This is deprecated, but nothing else does it
        self.set_focus_chain([first, second])
        self.placed = self.wanted = None  # where the line is, and what was asked for
        self.on_change = lambda: None  # what to do once its size was chosen, or forgotten

    def do_size_allocate(self, area):
        length = area.height if self.vertical else area.width
        if self.placed is not None and self.get_position() != self.placed:  # it was dragged
            moved = self.get_position() - self.placed
            self.size = max(1, self._length_of_kept() + (moved if self.kept_first else -moved))
            self.wanted = self.size, length  # it is already there
            self.on_change()
        wanted = self.size or self.usual(length), length
        if wanted != self.wanted:  # not each time: a part may need more than what is asked for
            self.wanted = wanted
            handle = self.style_get_property("handle-size")
            self.set_position(max(0, wanted[0] if self.kept_first else length - handle - wanted[0]))
        Gtk.Paned.do_size_allocate(self, area)
        self.placed = self.get_position()

    def _length_of_kept(self):
        kept = self.get_child1() if self.kept_first else self.get_child2()
        return kept.get_allocated_height() if self.vertical else kept.get_allocated_width()

    def forget(self):
        """Back to the usual size."""
        self.size = 0
        self.queue_resize()
        self.on_change()


def menu(*entries):
    """A menu of (text, action); None is a line."""
    widget = Gtk.Menu()
    for entry in entries:
        item = Gtk.SeparatorMenuItem() if entry is None else Gtk.MenuItem(label=entry[0])
        if entry:
            item.connect("activate", lambda _item, action=entry[1]: action())
        widget.append(item)
    widget.show_all()
    return widget


def clear(container):
    for child in container.get_children():
        child.destroy()


def changed(widget, content):
    """Whether a widget must be filled again. For nothing, it would take a click or the keyboard from the user."""
    before, widget.content = getattr(widget, "content", None), content
    return content != before


def keep_keyboard(window, usual):
    """GTK takes the keyboard from what is disabled, hidden or destroyed, and then gives it to nobody.

    What is only disabled has it again as soon as it is enabled. Else ``usual()`` gives it. Something else may have it
    by then.
    """

    def lost(_window, widget):
        if not widget:
            GLib.idle_add(give, window.get_focus())  # it is still what had it

    def give(last):
        if window.get_focus() or not window.get_mapped():
            return
        if not last.get_mapped():
            usual()
        elif last.is_sensitive():
            last.grab_focus()
        else:
            last.connect("state-flags-changed", changes)

    def changes(last, _before):
        if last.is_sensitive():
            last.disconnect_by_func(changes)
            give(last)

    window.connect("set-focus", lost)


def in_background(owner, work, done):
    """Runs ``work`` without blocking the window, then ``done(result)``. An exception is a result too.

    The answer is dropped if ``owner``, a widget, was destroyed in the meantime.
    """
    closed = []
    handler = owner.connect("destroy", closed.append)

    def answer(result):
        if not closed:
            owner.disconnect(handler)
            done(result)

    def run():
        try:
            result = work()
        except Exception as error:
            result = error
        GLib.idle_add(answer, result)

    threading.Thread(target=run, daemon=True).start()


def open_on_github(widget, address):
    """Opens a page whose address comes from the history, and maybe from a file that was imported."""
    if address.startswith("https://github.com/"):
        open_page(widget, address)
    else:
        say(widget.get_toplevel(), "It was not opened", f"This address does not lead to GitHub: {address}")


def open_page(widget, address):
    """Opens a page or a folder with the program that the desktop has chosen for it."""
    window = widget.get_toplevel()
    try:
        Gtk.show_uri_on_window(window if window.is_toplevel() else None, address, Gdk.CURRENT_TIME)
    except GLib.Error as error:
        say(window, "It could not be opened", f"{address}\n\n{error.message}")


def say(parent, title, text=""):
    """A message with one button."""
    dialog = Gtk.MessageDialog(
        transient_for=parent if isinstance(parent, Gtk.Window) else None, modal=True, text=title, secondary_text=text
    )
    dialog.add_button("Close", Gtk.ResponseType.CLOSE)
    dialog.connect("response", lambda *_: dialog.destroy())
    dialog.show_all()


def trying(parent, action):
    """Runs an action of launch.py and says what is missing."""
    try:
        action()
    except launch.Missing as error:
        say(parent, "It could not be opened", str(error))
