"""The right side of the window: figures, chart, origins and activity of one repository or of all."""

from datetime import date, timedelta

from . import clones, figures, words
from .chart import Chart
from .gtk import Gtk, Pango
from .queries import CAN_PUSH
from .widgets import (
    DropDown,
    Split,
    age,
    box,
    button,
    changed,
    clear,
    escape,
    in_background,
    label,
    menu,
    open_on_github,
    say,
    scrolled,
    tell_ages,
)

EVENTS = 100  # lines of activity
LOWEST = 90  # pixels, for the lists below the chart
VERBS = {"issue": "opened", "pull": "proposed", "comment": "commented on", "review": "reviewed"}
SOURCES = {"referrer": "Referring sites", "page": "Popular pages"}


class Tile(Gtk.RadioButton):
    """A figure of the period; clicking it shows its chart. None of its three lines is ever cut."""

    def __init__(self, group, metric):
        super().__init__(group=group, draw_indicator=False)
        self.metric = metric
        self.unit = "<span size='small' weight='normal'>/day</span>" if metric.kind == figures.AVERAGE else ""
        whole = {"ellipsize": Pango.EllipsizeMode.NONE, "xalign": 0.5}
        self.title = label(f"<small>{metric.short or metric.name}</small>", markup=True, dim=True, **whole)
        self.value, self.note = label(**whole), label(dim=True, **whole)
        self.add(box(self.title, self.value, self.note, vertical=True, spacing=0))
        self.get_accessible().set_name(metric.name)
        self.get_style_context().add_class("tile")

    def show_figure(self, figure):
        """The number is pale if it is not complete, like the bars of the chart. The tooltip tells the rest."""
        unit = self.unit if figure.number is not None else ""
        strength = " alpha='55%'" if figure.partial else ""
        self.value.set_markup(f"<span size='large' weight='bold'{strength}>{words.short(figure.number)}{unit}</span>")
        change = words.signed(figure.gained, words.short) if figure.gained else figure.change
        self.note.set_markup(f"<small>{escape(change)}</small>")
        summary = " · ".join(filter(None, [figure.value, figure.change, figure.note]))
        self.set_tooltip_text(f"{self.metric.name}: {summary}\n{figure.help}")


class Tiles(Gtk.FlowBox):
    """All the figures in one row, of the same width if there is room for it. If not, in two rows."""

    def __init__(self, tiles):
        super().__init__(column_spacing=4, row_spacing=4, selection_mode=Gtk.SelectionMode.NONE)
        self.tiles, self.half = tiles, (len(tiles) + 1) // 2
        self.set_min_children_per_line(self.half)
        for tile in tiles:
            self.add(tile)
            tile.get_parent().set_can_focus(False)  # what GTK puts around each of them
            tile.get_parent().get_style_context().add_class("tile")

    def row_width(self, equal=True):
        """What one row needs."""
        widths = [tile.get_parent().get_preferred_width()[1] for tile in self.tiles]
        needed = max(widths) * len(widths) if equal else sum(widths)
        return needed + self.get_column_spacing() * (len(widths) - 1)

    def do_get_preferred_height_for_width(self, width):
        one_row, equal = width >= self.row_width(equal=False), width >= self.row_width()
        self.set_homogeneous(equal or not one_row)
        self.set_max_children_per_line(len(self.tiles) if one_row else self.half)
        return Gtk.FlowBox.do_get_preferred_height_for_width(self, width)


class Panel(Gtk.ScrolledWindow):
    def __init__(self, actions, settings):
        """With what was shown last."""
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.store, self.actions = None, actions  # the history is given once it is open
        self.repositories, self.period, self.today = [], settings["period"], None
        self.metric, self.unit = settings["last"].get("figure"), settings["last"].get("unit")
        if self.metric not in figures.METRICS:
            self.metric = "views"
        self.on_change = lambda: None  # what to do once another chart was chosen
        self.folder = self.pulling = None  # the clone that is shown, and the one that is being updated
        self.filling = False
        content = box(vertical=True, spacing=8, margin=10, margin_top=4)
        for widget in (self._make_heading(), self._make_tiles()):
            content.pack_start(widget, False, False, 0)
        chart, lists = self._make_chart(), self._make_lists()
        height = settings["layout"].get("lists", 0)
        self.split = Split(chart, lists, lists, self._usual_height, height, vertical=True)
        content.pack_start(self.split, True, True, 0)
        self.add(content)

    # ------------------------------------------------------------------------ building

    def _make_heading(self):
        self.name, self.about = label(hexpand=True), label(dim=True)
        self.open_button, self.open_menu = button(), Gtk.MenuButton(tooltip_text="Other ways to open it")
        open_box = box(self.open_button, self.open_menu, spacing=0)
        open_box.get_style_context().add_class("linked")
        self.buttons = box(open_box, button("GitHub", help="Opens its page on GitHub", clicked=self._open_page))
        self.clone_text = label(hexpand=True, wrap=True, lines=2, ellipsize=Pango.EllipsizeMode.END)
        self.pull = button("Pull", help="Brings the new commits of GitHub into the local clone", clicked=self._pull)
        self.spinner = Gtk.Spinner(active=True, no_show_all=True)
        self.clone = box(Gtk.Image(icon_name="folder-symbolic"), self.clone_text, self.spinner, self.pull)
        return box(box(self.name, self.buttons), self.about, self.clone, vertical=True, spacing=2)

    def _make_tiles(self):
        self.tiles, group = {}, None
        for key, metric in figures.METRICS.items():
            tile = self.tiles[key] = Tile(group, metric)
            group = group or tile
            tile.connect("toggled", self._tile_chosen, key)
        self.tiles[self.metric].set_active(True)
        self.row = Tiles(list(self.tiles.values()))
        return self.row

    def natural_width(self):
        """With all the figures in one row."""
        margins = self.row.get_parent().get_margin_start() + self.row.get_parent().get_margin_end()
        return max(self.get_preferred_width()[0], self.row.row_width() + margins)

    def _make_chart(self):
        self.title, self.note = label(), label(dim=True, hexpand=True)
        self.units = DropDown(tooltip_text="How the days are grouped")
        self.units.get_accessible().set_name("How the days are grouped")
        self.units.connect("changed", self._unit_chosen)
        self.chart = Chart()
        return box(box(self.title, self.note, self.units), self.chart, vertical=True, spacing=4)

    def _make_lists(self):
        """The activity on the left, and on the right where the visitors come from: both use the whole height."""
        self.referrers, self.pages, self.activity = (Gtk.Grid(column_spacing=10, row_spacing=3) for _ in range(3))
        self.headings, sources = {}, box(vertical=True, spacing=4)
        for kind, grid in (("referrer", self.referrers), ("page", self.pages)):
            self.headings[kind] = label(wrap=True, margin_top=4)
            sources.add(self.headings[kind])
            sources.add(grid)
        self.sources, self.traffic = sources, scrolled(sources)
        self.recent = label("<b>Recent activity</b>", markup=True, margin_top=4)
        activity = box(self.recent, vertical=True, spacing=4)
        activity.pack_start(scrolled(self.activity), True, True, 0)
        lists = Gtk.Grid(column_homogeneous=True, column_spacing=16, height_request=LOWEST)
        for part, place, columns in ((activity, 0, 5), (self.traffic, 5, 4)):
            part.set_vexpand(True)
            lists.attach(part, place, 0, columns, 1)
        return lists

    def _usual_height(self, length):
        """Of the lists: what they hold, up to four tenths of what they share with the chart."""
        title = self.recent.get_preferred_height()[1] + 8
        needed = self.activity.get_preferred_height()[1] + title
        if self.traffic.get_visible():
            needed = max(needed, self.sources.get_preferred_height()[1])
        return max(LOWEST, min(needed, length * 4 // 10))

    # ------------------------------------------------------------------------ content

    def show_repositories(self, repositories, title, period, today):
        """One repository, or all of them."""
        if period != self.period or repositories != self.repositories:
            self.unit = self.unit if period == self.period else None
        self.repositories, self.period, self.today = repositories, period, today
        single = repositories[0] if len(repositories) == 1 and title is None else None
        self.single = single
        self.name.set_markup(f"<span size='x-large' weight='bold'>{escape(title or single.short)}</span>")
        self.name.set_tooltip_text(single.name if single else None)
        about = self._about(single) if single else words.plural(len(repositories), "repository", "repositories")
        self.about.set_text(about)
        self.about.set_tooltip_text(about)
        self.show_clone()
        for key, tile in self.tiles.items():
            tile.show_figure(figures.figure(repositories, key, period, today))
        self._show_metric()
        self._show_sources(single)
        self._show_activity(repositories, single)

    @staticmethod
    def _about(repository):
        row = repository.row
        states = [repository.absent] if row["gone"] else []
        states += [name for name in ("private", "fork", "archived") if row[name]]
        return " · ".join([*states, row["description"] or "No description"])

    def show_clone(self):
        """The local clone, whose state is read in the background."""
        self.clone.set_visible(bool(self.single))
        self.buttons.set_visible(bool(self.single))
        if not self.single:
            return
        (text, action), *others = self.actions.open_with(self.single)
        folders, missing = self.actions.folders(self.single), self.actions.missing(self.single)
        self.folder = folders[0] if folders else None
        if changed(self.clone, [self.single.name, folders, missing, text, [name for name, _ in others]]):
            self.open_button.set_label(text)
            if getattr(self, "opening", None):
                self.open_button.disconnect(self.opening)
            self.opening = self.open_button.connect("clicked", lambda *_: action())
            self.open_menu.set_popup(menu(*others))
            self.open_menu.set_visible(bool(others))
            self.pull.hide()
            gone = f"{words.path(missing)} is not there. See Preferences › Local clones." if missing else ""
            self._show_clone_text("reading its state…" if folders else gone)
        self.spinner.set_visible(bool(folders) and self.folder == self.pulling)
        if folders and self.folder == self.pulling:
            self._show_clone_text("bringing the new commits…")
        elif folders:
            row, folder = self.single.row, self.folder
            in_background(
                self,
                lambda: clones.state(folder, row["branch"], row["head"]),
                lambda state: self._state_read(folder, state),
            )

    def _show_clone_text(self, text):
        self.clone_text.set_text(f"Clone: {text}" if text else "No local clone")
        self.clone_text.set_tooltip_text("\n".join(filter(None, [self.folder, text])) or None)

    def _state_read(self, folder, state):
        if folder == self.folder and folder != self.pulling:
            known = isinstance(state, clones.State)
            self._show_clone_text(state.text if known else f"its state could not be read ({state})")
            self.pull.set_visible(known and state.can_pull)

    def _pull(self):
        folder = self.pulling = self.folder
        self.pull.set_sensitive(False)
        self.show_clone()

        def done(problem):
            self.pulling = None
            self.pull.set_sensitive(True)
            if problem:
                say(self.get_toplevel(), "The clone was not updated", str(problem))
            if folder == self.folder:
                self.show_clone()

        in_background(self, lambda: clones.pull(folder), done)

    def _open_page(self):
        self.actions.pages(self.single)[0][1]()

    # ------------------------------------------------------------------------ chart

    def _tile_chosen(self, tile, key):
        if tile.get_active():
            self._choose(key)

    def _choose(self, key):
        if key != self.metric:
            self.metric, self.unit = key, None
            self.tiles[key].set_active(True)
            self._show_metric()
            self.on_change()

    def _unit_chosen(self, combo):
        if not self.filling:
            self.unit = combo.get_active_id()
            self._show_metric()
            self.on_change()

    def _show_metric(self):
        drawing = figures.drawing(self.repositories, self.metric, self.period, self.today, self.unit)
        figure = figures.figure(self.repositories, self.metric, self.period, self.today)
        self.filling = True
        units = figures.units_of(self.metric)
        if changed(self.units, units):
            self.units.remove_all()
            for unit, name in units.items():
                self.units.append(unit, name)
        self.units.set_active_id("total" if drawing.line else drawing.unit)
        self.units.set_visible(not drawing.empty)
        self.filling = False
        self.title.set_markup(f"<b>{escape(drawing.title)}</b>")
        told = [figure.value, figure.change, figure.note]
        if drawing.title != figures.METRICS[self.metric].name:  # what is new, and not the total
            told = told[1:]
        self.note.set_text("" if drawing.empty else " · ".join(filter(None, told)))
        self.note.set_tooltip_text(figure.help)
        text = " ".join(filter(None, [figure.value, figure.change, f"({figure.note})" if figure.note else ""]))
        self.chart.show_drawing(drawing, f"{drawing.title}, {figures.PERIODS[self.period]}: {text}")

    # ------------------------------------------------------------------------ lists

    def _show_sources(self, single):
        self.traffic.set_visible(bool(single) and (single.refused or not single.row["no_traffic"]))
        for kind, grid in (("referrer", self.referrers), ("page", self.pages)):
            clear(grid)
            rows = self.store.sources(single.id, kind) if single else []
            read = self.store.sources_read(single.id, kind) if single else ""
            recent = read >= (self.today - timedelta(days=figures.FRESH)).isoformat()
            period = (
                "last 14 days" if recent else f"14 days before {words.day(date.fromisoformat(read))}" if read else ""
            )
            whole = period.replace(" ", "\N{NO-BREAK SPACE}") if recent else period  # it may go to the next line
            self.headings[kind].set_markup(f"<b>{SOURCES[kind]}</b>  <span alpha='55%'>{whole}</span>")
            self.headings[kind].set_tooltip_text(f"Read on {words.day(date.fromisoformat(read))}" if read else None)
            for number, row in enumerate(rows):
                name = row["name"]
                if kind == "page":
                    name = name[len(single.name) + 1 :] or "/ (first page)"
                help_text = (
                    f"{row['name']}\n{words.plural(row['views'], 'view')} by {words.plural(row['visitors'], 'visitor')}"
                    f" in the {period}\nFirst seen on {row['since']}"
                )
                views = label(words.number(row["views"]), dim=True, tooltip_text=help_text, halign=Gtk.Align.END)
                grid.attach(label(name, hexpand=True, tooltip_text=help_text), 0, number, 1, 1)
                grid.attach(views, 1, number, 1, 1)
            if not rows:
                text = f"Nothing in the {period}" if read else "Not known yet"
                grid.attach(label(text, dim=True, wrap=True), 0, 0, 1, 1)
            grid.show_all()

    def _show_activity(self, repositories, single):
        numbers = ",".join(str(repository.id) for repository in repositories)
        rows = self.store.rows(
            f"SELECT events.*, name FROM events JOIN repositories ON id = repository WHERE repository IN ({numbers})"
            " ORDER BY at DESC LIMIT ?",
            EVENTS + 1,
        )
        nothing = "Nothing yet from other people"
        if not any(repository.row["permission"] in (*CAN_PUSH, None) for repository in repositories):
            nothing = "It is read in the repositories that you maintain only"
        elif not all(repository.heard for repository in repositories):
            nothing = "Not known yet"
        if not changed(self.activity, [bool(single), nothing, *map(tuple, rows)]):
            tell_ages(self.activity)
            return
        clear(self.activity)
        for number, row in enumerate(rows[:EVENTS]):
            text = f"{row['actor']} {VERBS[row['kind']]} “{row['title']}”"
            if not single:
                text = f"{row['name'].split('/')[-1]}: {text}"
            line = button(clicked=lambda url=row["url"]: open_on_github(self, url), flat=True)
            line.add(label(text, hexpand=True))
            line.set_tooltip_text("\n".join(filter(None, [row["name"], text, row["text"]])))
            line.get_accessible().set_name(text)
            self.activity.attach(line, 0, number, 1, 1)
            self.activity.attach(age(row["at"]), 1, number, 1, 1)
        text = "The older ones are on GitHub" if len(rows) > EVENTS else "" if rows else nothing
        if text:
            self.activity.attach(label(text, dim=True), 0, len(rows[:EVENTS]), 2, 1)
        self.activity.show_all()
