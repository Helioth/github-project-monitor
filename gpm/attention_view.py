"""The list of what needs your attention, on top of the window."""

from .gtk import Gtk
from .notify import line_text, lines
from .widgets import age, box, button, changed, clear, label, scrolled, tell_ages

ICONS = {
    "review": "document-edit-symbolic",
    "assigned": "avatar-default-symbolic",
    "failed": "dialog-warning-symbolic",
    "waiting": "mail-unread-symbolic",
}
SHOWN = 4
PARTS = "url", "kind", "name", "title", "actor", "at"  # what a line shows; it was notified or not, and this is not said


class AttentionList(Gtk.Box):
    """``open_item(item)`` opens a page; ``set_done(items, done)`` hides them until something new happens, or not."""

    def __init__(self, open_item, set_done, complete=False, unfolded=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=10, margin_end=10)
        self.open_item, self.set_done = open_item, set_done
        self.items, self.complete, self.unfolded = [], complete, unfolded
        self.known = False  # whether everything was read once
        self.on_change = lambda: None  # what to do once more or less of them is shown
        self.last = []  # those that were set aside last
        self.title = label(hexpand=True)
        self.undo = button("Undo", clicked=self._undo, flat=True, no_show_all=True)
        self.undo.set_tooltip_text("Brings back what was set aside last")
        self.toggle = button("", clicked=self._toggle, flat=True, no_show_all=True)
        self.pack_start(box(self.title, self.undo, self.toggle), False, False, 0)
        self.grid = Gtk.Grid(column_spacing=8)
        self.scroll = scrolled(self.grid, propagate_natural_height=True)
        self.pack_start(self.scroll, False, False, 0)

    def fit(self, height):
        """In a window of this height: no more than half of it, then a bar."""
        self.scroll.set_max_content_height(height // 2)

    def show_items(self, items, known):
        self.items, self.known = items, known
        if changed(self.grid, [known, *([item[part] for part in PARTS] for item in items)]):
            self._fill()
        tell_ages(self.grid)
        shown = {item["url"] for item in items}
        self.last = [item for item in self.last if item["url"] not in shown]  # something new happened to the others
        self.undo.set_visible(bool(self.last))

    def _done(self, items):
        if self.set_done(items, True):
            self.last = items
            self.undo.show()

    def _undo(self):
        if self.set_done(self.last, False):
            self.last = []
            self.undo.hide()

    def _toggle(self):
        self.complete = not self.complete
        self._fill()
        self.on_change()

    def _unfold(self):
        self.unfolded = not self.unfolded
        self._fill()
        self.on_change()

    def _fill(self):
        count, groups = len(self.items), lines(self.items)
        nothing = "Nothing needs your attention" if self.known else "What needs your attention is not known yet"
        self.title.set_markup(f"<b>Needs your attention</b>  ({count})" if count else nothing)
        self.title.set_sensitive(bool(count))
        self.toggle.set_visible(len(groups) > SHOWN)
        self.toggle.set_label("Show fewer" if self.complete else "Show all")
        self.scroll.set_visible(bool(count))
        held = self.grid.get_focus_child()  # the button that has the keyboard
        place = [self.grid.child_get_property(held, side) for side in ("left-attach", "top-attach")] if held else None
        clear(self.grid)
        rows = []
        for group in groups if self.complete else groups[:SHOWN]:
            rows.append(self._line(group))
            if len(group) > 1 and self.unfolded:
                rows += [self._line([item], inside=True) for item in group]
        needed = Gtk.PolicyType.AUTOMATIC if len(rows) > SHOWN else Gtk.PolicyType.NEVER  # a bar needs some height
        self.scroll.set_policy(Gtk.PolicyType.NEVER, needed)
        for row, widgets in enumerate(rows):
            for column, widget in enumerate(widgets):
                self.grid.attach(widget, column, row, 1, 1)
        self.grid.show_all()
        if place and rows:  # it goes to the line that is there now
            bar = self.scroll.get_vadjustment()
            position = bar.get_value()
            self.grid.get_child_at(place[0], min(place[1], len(rows) - 1)).grab_focus()
            bar.set_value(position)  # GTK has scrolled to this button, which has no place yet

    def _line(self, group, inside=False):
        """The widgets of an item, or of several that unfold."""
        first, text, several = group[0], line_text(group), len(group) > 1
        help_text = "Shows them one by one" if several else f"{text}\nOpens it on GitHub"
        opening = button(clicked=self._unfold if several else lambda: self.open_item(first), help=help_text, flat=True)
        opening.add(label(text, hexpand=True))
        opening.get_accessible().set_name(text)
        done = button("Done", clicked=lambda: self._done(group), flat=True)
        done.set_tooltip_text("Hides it until something new happens" if not several else "Hides all of them")
        icon = "pan-down-symbolic" if self.unfolded else "pan-end-symbolic"
        name = "" if several else first["name"]
        return (
            Gtk.Image(icon_name=icon if several else ICONS[first["kind"]], margin_start=20 if inside else 4),
            label(name.split("/")[-1], dim=True, max_width_chars=24, tooltip_text=name),
            opening,
            age(first["at"]),
            done,
        )
