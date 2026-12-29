"""The Help window: the documents of the program, read on this computer.

They are thus those of this very version, without the network. On GitHub, they may be those of another one.
"""

import weakref
from pathlib import Path

from . import NAME, config, markdown
from .gtk import Gdk, GLib, Gtk, Pango
from .places import Place
from .widgets import box, label, open_page, scrolled

GUIDE = "docs/how-it-works.md"  # each part of it has its line on the left; so has each of the others as a whole
OTHERS = "CHANGELOG.md", "SECURITY.md"
SIZES = {1: "x-large", 2: "x-large", 3: "large"}
READ_ON = {  # the keyboard is on the left: there, these keys would go to other parts
    Gdk.KEY_Page_Down: Gtk.ScrollType.PAGE_DOWN,
    Gdk.KEY_KP_Page_Down: Gtk.ScrollType.PAGE_DOWN,
    Gdk.KEY_space: Gtk.ScrollType.PAGE_DOWN,
    Gdk.KEY_Page_Up: Gtk.ScrollType.PAGE_UP,
    Gdk.KEY_KP_Page_Up: Gtk.ScrollType.PAGE_UP,
}


class HelpWindow(Gtk.Window):
    def __init__(self, layout, save):
        super().__init__(title=f"Help – {NAME}")
        Gtk.WindowGroup().add_window(self)  # it can be read while another window waits for an answer
        self.place = Place(self, "help", layout, save, (940, 720))
        self.parts = {}  # {title: its widget}, those that have a line on the left
        self.titles = {}  # {document: its first title}
        self.index = Gtk.ListBox()
        for signal in ("row-selected", "row-activated"):  # with the arrow keys; by a click on the one that is selected
            self.index.connect(signal, lambda _, row: self._go_to(row))
        self.page = box(vertical=True, spacing=8, margin=18)
        for name in (GUIDE, *OTHERS):
            self._add_document(name)
        self.scroll = scrolled(self.page)
        content = box(scrolled(self.index, width_request=230), Gtk.Separator(), spacing=0)
        content.pack_start(self.scroll, True, True, 0)
        self.add(content)
        keys = Gtk.AccelGroup()
        self.add_accel_group(keys)
        keys.connect(Gdk.KEY_Escape, 0, Gtk.AccelFlags.VISIBLE, lambda *_: self.destroy() or True)
        for key, step in READ_ON.items():
            keys.connect(key, 0, Gtk.AccelFlags.VISIBLE, lambda *_, step=step: self._read_on(step))
        self.show_all()
        self.show_section(next(iter(self.parts), ""))

    def show_section(self, title):
        if title in self.parts:
            row = self.index.get_row_at_index(list(self.parts).index(title))
            self.index.select_row(None)  # it may be the one that is selected, while something else is read
            self.index.select_row(row)
            row.grab_focus()  # the arrow keys go on from there

    def _go_to(self, row):
        def scroll():
            place = self.parts[row.title].translate_coordinates(self.page, 0, 0)
            if place:
                self.scroll.get_vadjustment().set_value(place[1] - 10)

        if row:
            GLib.idle_add(scroll, priority=GLib.PRIORITY_LOW)  # once everything has its place

    def _read_on(self, step):
        self.scroll.emit("scroll-child", step, False)
        return True

    # ------------------------------------------------------------------------ the documents

    def _add_document(self, name):
        try:
            blocks = markdown.read((config.PROGRAM / name).read_text(encoding="utf-8"))
        except OSError:  # this copy of the program was made without it
            return
        for block in blocks:
            if name == GUIDE and block.kind == markdown.TITLE and block.level == 1:
                continue  # that of the window says it
            widget = self._make(block)
            self.page.pack_start(widget, False, False, 0)
            if block.kind == markdown.TITLE and block.level == (2 if name == GUIDE else 1):
                self._add_line(widget)
                self.titles.setdefault(Path(name).name, widget.get_text())

    def _add_line(self, widget):
        """The title of a part, on the left."""
        row = Gtk.ListBoxRow()
        row.title = widget.get_text()
        row.add(label(row.title, margin=7, margin_start=12, margin_end=12))
        self.index.add(row)
        self.parts[row.title] = widget

    def _make(self, block):
        if block.kind == markdown.TITLE:
            text = f"<span size='{SIZES.get(block.level, 'medium')}' weight='bold'>{block.text}</span>"
            return self._paragraph(text, margin_top=18 if block.level < 3 else 8)
        if block.kind == markdown.CODE:
            return self._paragraph(f"<tt>{block.text}</tt>", margin_start=16)
        if block.kind == markdown.TABLE:
            return self._table(block.rows)
        if block.kind == markdown.ITEM:
            text = self._paragraph(block.text)
            text.set_hexpand(True)
            mark = Gtk.Label(label=block.mark, valign=Gtk.Align.START)
            return box(mark, text, spacing=8, margin_start=10 + 20 * block.level)
        return self._paragraph(block.text)

    def _paragraph(self, text, narrowest=20, **properties):
        """``narrowest`` is in characters. Without it, GTK first tries one line for each letter: this takes seconds."""
        properties.update(selectable=True, can_focus=False, width_chars=narrowest)
        widget = label(text, markup=True, wrap=True, **properties)
        widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)  # a long address does not widen the window
        follow = weakref.WeakMethod(self._follow)  # a text that knows its window keeps it in memory once it is closed
        widget.connect("activate-link", lambda link, address: follow()(link, address))
        return widget

    def _table(self, rows):
        grid = Gtk.Grid(column_spacing=18, row_spacing=6, margin_start=10)
        for number, row in enumerate(rows):
            for column, text in enumerate(row):
                text = f"<b>{text}</b>" if number == 0 else text
                cell = self._paragraph(text, narrowest=8, valign=Gtk.Align.START)
                cell.set_max_width_chars(28 if column == 0 else 50)
                cell.set_hexpand(column > 0)
                grid.attach(cell, column, 2 * number, 1, 1)
            grid.attach(Gtk.Separator(), 0, 2 * number + 1, len(row), 1)
        return grid

    def _follow(self, _label, address):
        """A link to another part, or to another document, stays here; the others open in the browser."""
        document, _, part = address.partition("#")
        if "://" in address:
            open_page(self, address)
        elif document:
            self.show_section(self.titles.get(Path(document).name, ""))
        else:
            self.show_section(next((title for title in self.parts if markdown.anchor(title) == part), ""))
        return True
