"""The list of the repositories, with their figures of the period."""

from . import figures, words
from .gtk import Gdk, GLib, Gtk, Pango
from .widgets import colours, label, rgb, scrolled

NAME, FIGURE = 150, 80  # smallest widths of the columns, pixels
EVERYTHING = 0  # the number of the first row, “All repositories”
LONGEST = 40  # characters of a name that is shown whole, if there is room
BY_NAME = "name"  # an order that is not the one of a figure
ANY = "Ag…<b>Ag</b> 0+–"  # what the names and the figures are made of: letters and digits may come from two fonts
AROUND = 5  # pixels above a text, and below


def _which(one, other):
    """1 if the first is the largest, -1 if the second is, or 0."""
    return (one > other) - (one < other)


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
        self.gone = repositories[0].absent if number != EVERYTHING else ""
        self.figures = {key: figures.figure(repositories, key, period, today) for key in columns}
        self.curve = figures.spark(repositories, columns[0], period, today) if columns else []


class Beside(Gtk.Fixed):
    """The names, which are always seen, and their numbers, which have a bar when there is no room for all of them."""

    def __init__(self, names, numbers, width_of_names):
        super().__init__()
        self.put(names, 0, 0)  # do_size_allocate gives them their real place
        self.put(numbers, 0, 0)
        self.names, self.numbers, self.width_of_names = names, numbers, width_of_names

    def do_size_allocate(self, area):
        self.set_allocation(area)
        self.set_clip(area)
        width, height = area.width, area.height
        if self.numbers.get_visible():
            width -= self.numbers.get_preferred_width()[1]
            if width < NAME:  # there is a bar in any case: the names are whole, if they do not take more than half
                width = max(NAME, min(self.width_of_names(), area.width // 2))
            self._place(self.numbers, area, width, area.width - width, height)
            height = self.numbers.get_child().get_allocated_height()  # without the bar
        self._place(self.names, area, 0, width, height)

    @staticmethod
    def _place(widget, area, left, width, height):
        place = Gdk.Rectangle()
        place.x, place.y, place.width, place.height = area.x + left, area.y, width, height
        widget.size_allocate(place)


class RepositoryList(Gtk.Overlay):
    """Two lists of the same rows, side by side: they are one for who looks at them."""

    def __init__(self, selected, menu_of, order="", sorted_by=lambda order: None):
        """``selected(number)`` follows the selection; ``menu_of(repository)`` gives the menu of a right click.

        ``order`` is what the settings say of it. ``sorted_by(order)`` is called when another one is chosen.
        """
        super().__init__()
        self.selected, self.menu_of, self.order, self.sorted_by = selected, menu_of, order, sorted_by
        self.columns, self.query, self.updating = None, "", False
        self.name_width = NAME  # what the names need
        self.chosen = None  # the number of the last row that was selected
        self.menu_shown = False
        self.model = Gtk.ListStore(object)
        self.filtered = self.model.filter_new()
        self.filtered.set_visible_func(lambda model, position, _: self._matches(model[position][0]))
        self.sorted = Gtk.TreeModelSort(model=self.filtered)
        self.names, self.numbers = (Gtk.TreeView(model=self.sorted, enable_search=False) for _ in range(2))
        self.names.get_selection().connect("changed", self._changed)
        self.numbers.get_selection().connect("changed", lambda _: self._follow(self.numbers, self.names))
        for view in (self.names, self.numbers):
            view.connect("button-press-event", self._pressed)
            view.connect("popup-menu", lambda *_: self._popup(self._current()))
            view.connect("query-tooltip", self._tooltip)
            view.set_has_tooltip(True)
        self.names.get_style_context().add_class("names")
        self.names.get_accessible().set_name("Repositories")
        self.numbers.get_accessible().set_name("Figures of the repositories")
        self.names.connect("style-updated", lambda _: self._measure())  # other letters
        self.titles = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)  # of both halves: they have the same height
        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, ypad=AROUND, xpad=6)
        self._add_column(self.names, "Repository", 0, [(name, True, self._write_name)], expand=True)
        self.names.get_column(0).set_min_width(NAME)
        self.right = scrolled(self.numbers, hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_width=True)
        self.left = scrolled(self.names, vadjustment=self.right.get_vadjustment())  # they are scrolled together
        frame = Gtk.Frame(shadow_type=Gtk.ShadowType.IN)
        frame.add(Beside(self.left, self.right, lambda: self.name_width))
        self.add(frame)
        self.set_size_request(NAME + FIGURE, -1)
        self.nothing = label(dim=True, wrap=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, no_show_all=True)
        self.add_overlay(self.nothing)

    # ------------------------------------------------------------------------ content

    def show_repositories(self, repositories, columns, period, today):
        """Updates the rows in place: the selection, the order and the position are kept."""
        if columns != self.columns:
            self._make_columns(columns)
            self._sort()
        available = [r for r in repositories if not r.row["gone"]]
        titles = words.titles([r.name for r in repositories])
        rows = {r.id: Row(r.id, [r], titles[r.name], columns, period, today) for r in repositories}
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
        self._measure()
        self._select_again()
        self._show_whether_found()
        GLib.idle_add(self.numbers.columns_autosize)  # GTK leaves columns cut when their content has just changed

    def _measure(self):
        """The longest name, and the height of the rows: it is the same in both halves, whatever the fonts."""
        layout = self.names.create_pango_layout("")
        layout.set_markup(ANY)
        height = layout.get_pixel_size()[1] + 2 * AROUND
        for column in *self.names.get_columns(), *self.numbers.get_columns():
            for cell in column.get_cells():
                cell.set_fixed_size(-1, height)
        needed = [NAME]
        for (row,) in self.model:
            layout = self.names.create_pango_layout(row.title[:LONGEST])
            if row.number == EVERYTHING:
                layout.set_markup(f"<b>{row.title}</b>")
            needed.append(layout.get_pixel_size()[0])
        self.name_width = max(needed) + 20  # and what is around a name

    def natural_width(self, columns=0):
        """With all its columns, and the names whole unless they are very long. At the first start, for so many."""
        if self.columns is None:
            return NAME + FIGURE * columns
        return self.name_width + self.right.get_preferred_width()[1] + 2  # its frame

    def _make_columns(self, columns):
        self.columns = list(columns)
        self.right.set_visible(bool(columns))
        only = Gtk.PolicyType.EXTERNAL if columns else Gtk.PolicyType.AUTOMATIC  # the bar is that of the numbers
        self.left.set_policy(Gtk.PolicyType.NEVER, only)
        for column in self.numbers.get_columns():
            self.numbers.remove_column(column)
        for position, key in enumerate(columns, 1):
            text = Gtk.CellRendererText(xalign=1, ypad=AROUND, xpad=6)
            cells = [(text, True, self._write_figure(key))]
            if position == 1:
                cells.insert(0, (Curve(), False, self._draw_curve))
            metric = figures.METRICS[key]
            short = metric.short if metric.kind != figures.AVERAGE else ""  # a column does not say “/day” elsewhere
            self._add_column(self.numbers, short or metric.name, position, cells, key)

    def _add_column(self, view, title, position, cells, key=None, expand=False):
        column = Gtk.TreeViewColumn(title)
        column.set_expand(expand)
        for renderer, fills, write in cells:
            column.pack_start(renderer, fills)
            column.set_cell_data_func(renderer, write)
        self.sorted.set_sort_func(position, self._compare, (position, key))
        view.append_column(column)
        self.titles.add_widget(column.get_button())
        column.set_sort_column_id(position)  # once it has its place: its title then keeps room for the arrow
        # After GTK has done the same, but always with the smallest first
        column.connect("clicked", lambda _: self._title_clicked(key or BY_NAME))
        if key:
            column.set_alignment(1)

    def _shown_order(self):
        """The column that sorts, and whether the largest is first. The one that was chosen may not be shown."""
        key = self.order.lstrip("-")
        if key in (BY_NAME, *self.columns):
            return key, self.order.startswith("-")
        return (self.columns[0], True) if self.columns else (BY_NAME, False)

    def _sort(self):
        key, down = self._shown_order()
        position = [BY_NAME, *self.columns].index(key)
        self.sorted.set_sort_column_id(position, Gtk.SortType.DESCENDING if down else Gtk.SortType.ASCENDING)

    def _title_clicked(self, key):
        """The largest figures first, the names from A to Z; then the opposite."""
        before, down = self._shown_order()
        down = not down if key == before else key != BY_NAME
        self.order = f"-{key}" if down else key
        self._sort()
        self.sorted_by(self.order)

    def _compare(self, model, one, other, where):
        """In both orders, the row of all the repositories stays first, and equals follow their names, from A to Z.

        Unknown numbers are the smallest.
        """
        position, key = where
        rows = model[one][0], model[other][0]
        up = 1 if self.sorted.get_sort_column_id()[1] == Gtk.SortType.ASCENDING else -1  # GTK reverses what is told
        if EVERYTHING in (rows[0].number, rows[1].number):
            return -up if rows[0].number == EVERYTHING else up
        names = _which(*(row.title.lower() for row in rows))
        if not key:
            return names
        found = [row.figures.get(key) for row in rows]  # absent while the columns change
        return _which(*(-1 if not figure or figure.number is None else figure.number for figure in found)) or up * names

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
        model, position = self.names.get_selection().get_selected()
        return model[position][0] if position else None

    def select(self, number):
        """Selects a repository, or the first row if it is not there."""
        rows = {row[0].number: row.path for row in self.sorted}
        if rows:
            found = rows.get(number, min(rows.values()))
            self.names.get_selection().select_path(found)
            self.names.scroll_to_cell(found)  # both halves

    def _select_again(self):
        """The row that was chosen. While the search hides it, nothing else is: GTK would take the next one."""
        visible, known = ({row[0].number for row in model} for model in (self.sorted, self.model))
        lost = self.current() is None or self.current() != self.chosen
        if lost and (self.chosen in visible or self.chosen not in known):
            self.select(self.chosen)
            if self.current() != self.chosen:  # GTK had taken this row while they changed: it does not tell it again
                self._changed(None)
        elif lost:
            self.names.get_selection().unselect_all()
        self._follow(self.names, self.numbers)

    def take_keyboard(self):
        """GTK then selects the first row if none is. This is not a choice: nothing else is shown for that."""
        self.updating = True
        self.names.grab_focus()
        self.updating = False
        self._select_again()

    def _follow(self, view, other):
        """The choice made in a half of the list is that of the other half. Not while the rows change, one by one."""
        model, position = view.get_selection().get_selected()
        if self.updating:
            return
        if position:
            path = model.get_path(position)
            if other.get_cursor()[0] != path or not other.get_selection().path_is_selected(path):
                other.set_cursor(path, None, False)  # this also scrolls to it
        else:
            other.get_selection().unselect_all()

    def _changed(self, _selection):
        self._follow(self.names, self.numbers)
        if not self.updating and self.current() is not None:
            self.chosen = self.current()
            self.selected(self.chosen)

    # ------------------------------------------------------------------------ search, menu, tooltips

    def search(self, text):
        self.query, self.updating = text.strip().lower(), True
        self.filtered.refilter()
        self.updating = False
        self._select_again()
        self._show_whether_found()

    def choose_first(self):
        """The first one that was found. Returns whether there is one."""
        if self.query and len(self.sorted):
            self.names.set_cursor(Gtk.TreePath([0]), None, False)
        return bool(len(self.sorted))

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
        popup.attach_to_widget(self.names)
        popup.connect("show", lambda _: self._menu_changed(True))
        popup.connect("hide", lambda _: self._menu_changed(False))
        if event:
            popup.popup_at_pointer(event)
        else:  # with the keyboard: under its row, wherever the pointer is
            model, position = self.names.get_selection().get_selected()
            area = self.names.get_cell_area(model.get_path(position), self.names.get_column(0))
            below = Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST
            popup.popup_at_rect(self.names.get_bin_window(), area, *below, None)
        return True

    def _menu_changed(self, shown):
        """The tooltip of the row would stay over the menu, and hide its first lines."""
        self.menu_shown = shown
        self.names.trigger_tooltip_query()

    def _tooltip(self, view, x, y, keyboard, tooltip):
        found, *_, position = view.get_tooltip_context(x, y, keyboard)
        if not found or self.menu_shown:
            return False
        row = self.sorted[position][0]
        names = [words.plural(len(row.repositories), "repository", "repositories")]
        if row.number != EVERYTHING:
            repository = row.repositories[0]
            names = [repository.name, repository.row["description"], row.gone]
        tooltip.set_text("\n".join(filter(None, names)))
        view.set_tooltip_row(tooltip, self.sorted[position].path)
        return True
