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
        self.about = []  # what each line is about: an address, or what several items have in common
        self.aside = []  # what was set aside, one list for each time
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
        left = ([item for item in items if item["url"] not in shown] for items in self.aside)
        self.aside = [items for items in left if items]  # something new happened to the others
        self.undo.set_visible(bool(self.aside))

    def _done(self, items):
        if self.set_done(items, True):
            self.aside.append(items)
            self.undo.show()

    def _undo(self):
        last = self.aside.pop()
        if not self.set_done(last, False):
            self.aside.append(last)
        self.undo.set_visible(bool(self.aside))

    def _toggle(self):
        self.complete = not self.complete
        self._fill()
        self.on_change()

    def _unfold(self):
        self.unfolded = not self.unfolded
        self._fill()
        self.on_change()

    def _fill(self):
        keyboard = self._find_keyboard()
        count, groups = len(self.items), lines(self.items)
        nothing = "Nothing needs your attention" if self.known else "What needs your attention is not known yet"
        self.title.set_markup(f"<b>Needs your attention</b>  ({count})" if count else nothing)
        self.title.set_sensitive(bool(count))
        self.toggle.set_visible(len(groups) > SHOWN)
        self.toggle.set_label("Show fewer" if self.complete else "Show all")
        self.scroll.set_visible(bool(count))
        clear(self.grid)
        shown = []  # the items of each line, and whether it is inside another one
        for group in groups if self.complete else groups[:SHOWN]:
            shown.append((group, False))
            if len(group) > 1 and self.unfolded:
                shown += [([item], True) for item in group]
        self.about = [group[0]["url" if len(group) == 1 else "kind"] for group, _ in shown]
        needed = Gtk.PolicyType.AUTOMATIC if len(shown) > SHOWN else Gtk.PolicyType.NEVER  # a bar needs some height
        self.scroll.set_policy(Gtk.PolicyType.NEVER, needed)
        for row, line in enumerate(shown):
            for column, widget in enumerate(self._line(*line)):
                self.grid.attach(widget, column, row, 1, 1)
        self.grid.show_all()
        if keyboard and shown:
            self._give_keyboard(*keyboard)

    def _find_keyboard(self):
        """The column and the row of the button that has it, and what this row is about. Or None."""
        held = self.grid.get_focus_child()
        if not held:
            return None
        column, row = (self.grid.child_get_property(held, side) for side in ("left-attach", "top-attach"))
        return column, row, self.about[row]

    def _give_keyboard(self, column, row, about):
        """It stays on its item, or goes to the one that has taken its place."""
        row = self.about.index(about) if about in self.about else min(row, len(self.about) - 1)
        bar = self.scroll.get_vadjustment()
        position = bar.get_value()
        self.grid.get_child_at(column, row).grab_focus()
        bar.set_value(position)  # GTK has scrolled to this button, which has no place yet

    def _line(self, group, inside):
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
