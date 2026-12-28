"""The list of the repositories, with their figures of the period."""

from . import figures, words
from .gtk import Gdk, GLib, Gtk, Pango
from .widgets import colours, label, rgb, scrolled

NAME, FIGURE = 150, 80  # smallest widths of the columns, pixels
EVERYTHING = 0  # the number of the first row, “All repositories”
TITLES = {"issues": "Issues", "pulls": "Pull req."}  # shorter than elsewhere


class Curve(Gtk.CellRenderer):
    """A few small bars, pale where a repository is not known."""

    WIDTH, BAR = 48, 2

    def __init__(self):
        super().__init__()
        self.parts = []  # Buckets

    def do_get_preferred_width(self, _widget):
        return self.WIDTH, self.WIDTH

    def do_get_preferred_height(self, _widget):
        return 18, 18

    def do_render(self, cairo, widget, _background, area, flags):
        highest = max((part.value for part in self.parts if part.value), default=0)
        if not highest:
            return
        if flags & Gtk.CellRendererState.SELECTED:
            ink = rgb(widget.get_style_context().get_color(Gtk.StateFlags.SELECTED))
        else:
            ink = colours(widget, "theme_base_color")[2]
        for number, part in enumerate(self.parts):
            if part.value:
                height = max(1, (area.height - 4) * part.value / highest)
                x = area.x + number * area.width / len(self.parts)
                cairo.set_source_rgba(*ink, 1 if part.complete else 0.45)
                cairo.rectangle(x, area.y + area.height - 2 - height, self.BAR, height)
                cairo.fill()


class Row:
    """What the list shows of a repository, or of all of them."""

    def __init__(self, number, repositories, title, columns, period, today):
        self.number, self.title, self.repositories = number, title, repositories
        gone = number != EVERYTHING and repositories[0].row["gone"]
        self.gone = f"Not available on GitHub since {gone}" if gone else ""
        self.figures = {key: figures.figure(repositories, key, period, today) for key in columns}
        self.curve = figures.spark(repositories, columns[0], period, today) if columns else []


class RepositoryList(Gtk.Overlay):
    def __init__(self, selected, menu_of):
        """``selected(number)`` follows the selection; ``menu_of(repository)`` gives the menu of a right click."""
        super().__init__()
        self.selected, self.menu_of = selected, menu_of
        self.columns, self.query, self.updating = None, "", False
        self.chosen = None  # the number of the last row that was selected
        self.model = Gtk.ListStore(object)
        self.filtered = self.model.filter_new()
        self.filtered.set_visible_func(lambda model, position, _: self._matches(model[position][0]))
        self.sorted = Gtk.TreeModelSort(model=self.filtered)
        self.view = Gtk.TreeView(model=self.sorted, enable_search=False)
        self.view.get_accessible().set_name("Repositories")
        self.view.get_selection().connect("changed", self._changed)
        self.view.connect("button-press-event", self._pressed)
        self.view.connect("popup-menu", lambda *_: self._popup(self._current()))
        self.view.connect("query-tooltip", self._tooltip)
        self.view.set_has_tooltip(True)
        self.add(scrolled(self.view, shadow_type=Gtk.ShadowType.IN))
        self.nothing = label(dim=True, wrap=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, no_show_all=True)
        self.add_overlay(self.nothing)

    # ------------------------------------------------------------------------ content

    def show_repositories(self, repositories, columns, period, today):
        """Updates the rows in place: the selection, the order and the position are kept."""
        if self.columns is None:
            self._make_columns(columns)
            order = (1, Gtk.SortType.DESCENDING) if columns else (0, Gtk.SortType.ASCENDING)
            self.sorted.set_sort_column_id(*order)
        elif columns != self.columns:
            self._make_columns(columns)
        available = [r for r in repositories if not r.row["gone"]]
        owners = {r.name.split("/")[0] for r in repositories}
        rows = {
            r.id: Row(r.id, [r], r.name if len(owners) > 1 else r.short, columns, period, today) for r in repositories
        }
        if len(available) > 1:
            rows[EVERYTHING] = Row(EVERYTHING, available, "All repositories", columns, period, today)
        self.updating = True
        position = self.model.get_iter_first()
        while position:
            row = rows.pop(self.model[position][0].number, None)
            if row:
                self.model[position][0] = row
                position = self.model.iter_next(position)
            elif not self.model.remove(position):
                break
        for number in sorted(rows):
            self.model.append([rows[number]])
        self.updating = False
        self._select_again()
        self._show_whether_found()
        GLib.idle_add(self.view.columns_autosize)  # GTK leaves columns cut when their content has just changed

    def _make_columns(self, columns):
        self.columns = list(columns)
        for column in self.view.get_columns():
            self.view.remove_column(column)
        self.set_size_request(NAME + Curve.WIDTH + FIGURE * len(columns), -1)
        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=5, xpad=6)
        self._add_column("Repository", 0, [(name, True, self._write_name)], expand=True)
        for position, key in enumerate(columns, 1):
            text = Gtk.CellRendererText(xalign=1, xpad=6)
            cells = [(text, True, self._write_figure(key))]
            if position == 1:
                cells.insert(0, (Curve(), False, self._draw_curve))
            self._add_column(TITLES.get(key, figures.METRICS[key].name), position, cells, key)

    def _add_column(self, title, position, cells, key=None, expand=False):
        column = Gtk.TreeViewColumn(title)
        column.set_expand(expand)
        column.set_sort_column_id(position)
        if key:
            column.set_alignment(1)
            column.set_sort_order(Gtk.SortType.DESCENDING)
        for renderer, fills, write in cells:
            column.pack_start(renderer, fills)
            column.set_cell_data_func(renderer, write)
        self.sorted.set_sort_func(position, self._compare, (position, key))
        self.view.append_column(column)

    def _compare(self, model, one, other, where):
        """The row of all the repositories stays first, in both orders; unknown numbers are the smallest."""
        position, key = where
        first, second = model[one][0], model[other][0]
        if EVERYTHING in (first.number, second.number):
            up = self.sorted.get_sort_column_id()[1] == Gtk.SortType.ASCENDING
            return (-1 if first.number == EVERYTHING else 1) * (1 if up else -1)
        if key:
            found = [row.figures.get(key) for row in (first, second)]  # absent while the columns change
            values = [-1 if not figure or figure.number is None else figure.number for figure in found]
        else:
            values = [row.title.lower() for row in (first, second)]
        return (values[0] > values[1]) - (values[0] < values[1])

    def _write_name(self, _column, cell, model, position, _data):
        row = model[position][0]
        weight = Pango.Weight.BOLD if row.number == EVERYTHING else Pango.Weight.NORMAL
        cell.set_properties(text=row.title, weight=weight, strikethrough=bool(row.gone))

    def _write_figure(self, key):
        def write(_column, cell, model, position, _data):
            found = model[position][0].figures.get(key)
            if not found:
                return
            small = f"<small>{words.signed(found.gained, words.short)}</small>  " if found.gained else ""
            cell.set_property("markup", small + words.short(found.number))

        return write

    @staticmethod
    def _draw_curve(_column, cell, model, position, _data):
        cell.parts = model[position][0].curve

    # ------------------------------------------------------------------------ selection

    def current(self):
        """The number of the selected row, or None."""
        row = self._current()
        return row.number if row else None

    def _current(self):
        model, position = self.view.get_selection().get_selected()
        return model[position][0] if position else None

    def select(self, number):
        """Selects a repository, or the first row if it is not there."""
        rows = {row[0].number: row.path for row in self.sorted}
        if rows:
            self.view.get_selection().select_path(rows.get(number, min(rows.values())))

    def _select_again(self):
        """The row that was chosen. While the search hides it, nothing else is."""
        visible, known = ({row[0].number for row in model} for model in (self.sorted, self.model))
        lost = self.current() is None or self.current() != self.chosen
        if lost and (self.chosen in visible or self.chosen not in known):
            self.select(self.chosen)

    def _changed(self, _selection):
        if not self.updating and self.current() is not None:
            self.chosen = self.current()
            self.selected(self.chosen)

    # ------------------------------------------------------------------------ search, menu, tooltips

    def search(self, text):
        self.query = text.strip().lower()
        self.filtered.refilter()
        self._select_again()
        self._show_whether_found()

    def _show_whether_found(self):
        self.nothing.set_text(f"No repository has “{self.query}” in its name.")
        self.nothing.set_visible(bool(self.query) and not len(self.filtered))

    def _matches(self, row):
        if not row or not self.query:
            return bool(row)
        return row.number != EVERYTHING and self.query in row.repositories[0].name.lower()

    def _pressed(self, view, event):
        if event.button != Gdk.BUTTON_SECONDARY:
            return False
        found = view.get_path_at_pos(int(event.x), int(event.y))
        if found:
            view.get_selection().select_path(found[0])
            return self._popup(self.sorted[found[0]][0], event)
        return False

    def _popup(self, row, event=None):
        if not row or row.number == EVERYTHING:
            return False
        popup = self.menu_of(row.repositories[0])
        popup.attach_to_widget(self.view)
        popup.popup_at_pointer(event)
        return True

    def _tooltip(self, view, x, y, keyboard, tooltip):
        found, *_, position = view.get_tooltip_context(x, y, keyboard)
        if not found:
            return False
        row = self.sorted[position][0]
        names = [words.plural(len(row.repositories), "repository", "repositories")]
        if row.number != EVERYTHING:
            repository = row.repositories[0]
            names = [repository.name, repository.row["description"], row.gone]
        tooltip.set_text("\n".join(filter(None, names)))
        view.set_tooltip_row(tooltip, self.sorted[position].path)
        return True
