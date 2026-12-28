"""The list of what needs your attention, on top of the window."""

from . import words
from .gtk import Gtk
from .notify import sentence
from .widgets import box, button, clear, label, scrolled

ICONS = {
    "review": "document-edit-symbolic",
    "assigned": "avatar-default-symbolic",
    "failed": "dialog-warning-symbolic",
    "waiting": "mail-unread-symbolic",
}
SHOWN = 4
TALLEST = 260  # pixels, when everything is shown


class AttentionList(Gtk.Box):
    def __init__(self, open_item, set_done):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=10, margin_end=10)
        self.open_item, self.set_done = open_item, set_done
        self.items, self.complete = [], False
        self.title = label(hexpand=True)
        self.toggle = button("", clicked=self._toggle, flat=True, no_show_all=True)
        self.pack_start(box(self.title, self.toggle), False, False, 0)
        self.grid = Gtk.Grid(column_spacing=8)
        self.scroll = scrolled(self.grid, propagate_natural_height=True, max_content_height=TALLEST)
        self.pack_start(self.scroll, False, False, 0)

    def show_items(self, items):
        self.items = items
        self._fill()

    def _toggle(self):
        self.complete = not self.complete
        self._fill()

    def _fill(self):
        count = len(self.items)
        text = f"<b>Needs your attention</b>  ({count})" if count else "Nothing needs your attention"
        self.title.set_markup(text)
        self.title.set_sensitive(bool(count))
        self.toggle.set_visible(count > SHOWN)
        self.toggle.set_label("Show fewer" if self.complete else "Show all")
        self.scroll.set_visible(bool(count))
        needed = Gtk.PolicyType.AUTOMATIC if self.complete else Gtk.PolicyType.NEVER  # a bar needs some height
        self.scroll.set_policy(Gtk.PolicyType.NEVER, needed)
        clear(self.grid)
        for row, item in enumerate(self.items if self.complete else self.items[:SHOWN]):
            text = sentence(item)
            opening = button(
                clicked=lambda item=item: self.open_item(item), help=f"{text}\nOpens it on GitHub", flat=True
            )
            opening.add(label(text, hexpand=True))
            opening.get_accessible().set_name(text)
            done = button("Done", clicked=lambda item=item: self.set_done(item), flat=True)
            done.set_tooltip_text("Hides it until something new happens")
            widgets = (
                Gtk.Image(icon_name=ICONS[item["kind"]], margin_start=4),
                label(item["name"].split("/")[-1], dim=True, max_width_chars=24, tooltip_text=item["name"]),
                opening,
                label(words.ago(item["at"]), dim=True, tooltip_text=words.moment(item["at"])),
                done,
            )
            for column, widget in enumerate(widgets):
                self.grid.attach(widget, column, row, 1, 1)
        self.grid.show_all()
