"""The right side of the window: figures, chart, origins and activity of one repository or of all."""

from . import clones, figures, words
from .chart import Chart
from .gtk import Gtk
from .widgets import box, button, clear, escape, in_background, label, menu, open_page, say

LISTED = 6  # lines in each list below the chart
VERBS = {"issue": "opened", "pull": "proposed", "comment": "commented on", "review": "reviewed"}


class Tile(Gtk.RadioButton):
    """A figure of the period; clicking it shows its chart."""

    def __init__(self, group, title):
        super().__init__(group=group, draw_indicator=False)
        self.value, self.note = label(), label(dim=True)
        self.title = label(title, dim=True)
        self.add(box(self.title, self.value, self.note, vertical=True, spacing=0, margin=2))

    def show_figure(self, figure):
        self.value.set_markup(f"<span size='x-large' weight='bold'>{figure.value}</span>")
        self.note.set_markup(f"<small>{escape(' · '.join(filter(None, [figure.change, figure.note])))}</small>")
        self.set_tooltip_text(figure.help)


class Panel(Gtk.ScrolledWindow):
    def __init__(self, store, actions):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.store, self.actions = store, actions
        self.repositories, self.period, self.today = [], "30", None
        self.metric, self.unit = "views", None
        self.filling = False
        content = box(vertical=True, spacing=8, margin=10, margin_top=4)
        for widget in (self._make_heading(), self._make_clone(), self._make_tiles()):
            content.pack_start(widget, False, False, 0)
        content.pack_start(self._make_chart(), True, True, 0)
        content.pack_start(self._make_lists(), False, False, 0)
        self.add(content)

    # ------------------------------------------------------------------------ building

    def _make_heading(self):
        self.name, self.about = label(), label(dim=True)
        return box(self.name, self.about, vertical=True, spacing=2)

    def _make_clone(self):
        self.clone_text = label(hexpand=True)
        self.pull = button("Pull", help="Brings the new commits of GitHub into the local clone", clicked=self._pull)
        self.open_button = button()
        self.open_menu = Gtk.MenuButton(tooltip_text="Other ways to open it")
        open_box = box(self.open_button, self.open_menu, spacing=0)
        open_box.get_style_context().add_class("linked")
        github = button("GitHub", help="Opens its page on GitHub", clicked=self._open_page)
        self.clone = box(Gtk.Image(icon_name="folder-symbolic"), self.clone_text, self.pull, open_box, github)
        return self.clone

    def _make_tiles(self):
        row = Gtk.Box(spacing=6, homogeneous=True)
        self.tiles, group = {}, None
        for key in figures.MAIN:
            tile = Tile(group, figures.METRICS[key].name)
            group = group or tile
            tile.connect("toggled", self._tile_chosen, key)
            self.tiles[key] = tile
            row.pack_start(tile, True, True, 0)
        self.nothing = Gtk.RadioButton(group=group)  # is active when the metric is one of the others
        return row

    def _make_chart(self):
        self.metrics = Gtk.ComboBoxText(tooltip_text="What the chart shows")
        for key, metric in figures.METRICS.items():
            self.metrics.append(key, metric.name)
        self.metrics.connect("changed", lambda combo: self._choose(combo.get_active_id()))
        self.units = Gtk.ComboBoxText(tooltip_text="How the days are grouped")
        self.units.connect("changed", self._unit_chosen)
        self.summary = label(dim=True)
        self.chart = Chart()
        return box(box(self.metrics, self.units, self.summary), self.chart, vertical=True, spacing=4)

    def _make_lists(self):
        self.referrers, self.pages, self.activity = (Gtk.Grid(column_spacing=10, row_spacing=3) for _ in range(3))
        titles = "Where visitors come from", "Popular pages", "Recent activity"
        sections = [
            box(label(f"<b>{title}</b>", markup=True), grid, vertical=True, spacing=4)
            for title, grid in zip(titles, (self.referrers, self.pages, self.activity))
        ]
        self.traffic = Gtk.Box(spacing=16, homogeneous=True)
        for section in sections[:2]:
            self.traffic.pack_start(section, True, True, 0)
        return box(self.traffic, sections[2], vertical=True, spacing=10)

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
        states = [f"not available on GitHub since {row['gone']}"] if row["gone"] else []
        states += [name for name in ("private", "fork", "archived") if row[name]]
        return " · ".join([*states, row["description"] or "No description"])

    def show_clone(self):
        """The local clone, whose state is read in the background."""
        self.clone.set_visible(bool(self.single))
        if not self.single:
            return
        (text, action), *others = self.actions.open_with(self.single)
        self.open_button.set_label(text)
        if getattr(self, "opening", None):
            self.open_button.disconnect(self.opening)
        self.opening = self.open_button.connect("clicked", lambda *_: action())
        self.open_menu.set_popup(menu(*others))
        self.open_menu.set_visible(bool(others))
        folders = self.actions.folders(self.single)
        self.pull.hide()
        self.folder = folders[0] if folders else None
        self.clone_text.set_tooltip_text(self.folder)
        self.clone_text.set_text("Local clone: reading its state…" if folders else "No local clone on this computer")
        if folders:
            row, folder = self.single.row, self.folder
            in_background(
                self,
                lambda: clones.state(folder, row["branch"], row["head"]),
                lambda state: self._state_read(folder, state),
            )

    def _state_read(self, folder, state):
        if folder == self.folder and isinstance(state, clones.State):
            self.clone_text.set_text(f"Local clone: {state.text}")
            self.pull.set_visible(state.can_pull)

    def _pull(self):
        folder = self.folder
        self.pull.set_sensitive(False)
        self.clone_text.set_text("Local clone: bringing the new commits…")

        def done(problem):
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
        if tile.get_active() and not self.filling:
            self._choose(key)

    def _choose(self, key):
        if not self.filling and key != self.metric:
            self.metric, self.unit = key, None
            self._show_metric()

    def _unit_chosen(self, combo):
        if not self.filling:
            self.unit = combo.get_active_id()
            self._show_metric()

    def _show_metric(self):
        drawing = figures.drawing(self.repositories, self.metric, self.period, self.today, self.unit)
        self.filling = True
        self.tiles.get(self.metric, self.nothing).set_active(True)
        self.metrics.set_active_id(self.metric)
        self.units.remove_all()
        units = figures.units_of(self.metric)
        for unit, name in units.items():
            self.units.append(unit, name)
        self.units.set_active_id("total" if drawing.line else drawing.unit)
        self.units.set_visible(not drawing.empty)
        self.filling = False
        figure = figures.figure(self.repositories, self.metric, self.period, self.today)
        text = " ".join(filter(None, [figure.value, figure.change, f"({figure.note})" if figure.note else ""]))
        self.summary.set_text("" if self.metric in self.tiles else text)
        self.summary.set_tooltip_text(figure.help)
        self.chart.show_drawing(drawing, f"{drawing.title}, {figures.PERIODS[self.period]}: {text}")

    # ------------------------------------------------------------------------ lists

    def _show_sources(self, single):
        self.traffic.set_visible(bool(single) and not single.row["no_traffic"])
        for kind, grid in (("referrer", self.referrers), ("page", self.pages)):
            clear(grid)
            rows = self.store.sources(single.id, kind)[:LISTED] if single else []
            for number, row in enumerate(rows):
                name = row["name"]
                if kind == "page":
                    name = name[len(single.name) + 1 :] or "/ (first page)"
                help_text = (
                    f"{row['name']}\n{words.plural(row['views'], 'view')} by {words.plural(row['visitors'], 'visitor')}"
                    f" in the 14 days before {row['day']}\nFirst seen on {row['since']}"
                )
                views = label(words.number(row["views"]), dim=True, tooltip_text=help_text, halign=Gtk.Align.END)
                grid.attach(label(name, hexpand=True, tooltip_text=help_text), 0, number, 1, 1)
                grid.attach(views, 1, number, 1, 1)
            if not rows:
                grid.attach(label("Nothing in the last 14 days", dim=True), 0, 0, 1, 1)
            grid.show_all()

    def _show_activity(self, repositories, single):
        clear(self.activity)
        numbers = ",".join(str(repository.id) for repository in repositories)
        rows = self.store.rows(
            f"SELECT events.*, name FROM events JOIN repositories ON id = repository WHERE repository IN ({numbers})"
            " ORDER BY at DESC LIMIT ?",
            LISTED,
        )
        for number, row in enumerate(rows):
            text = f"{row['actor']} {VERBS.get(row['kind'], '')} “{row['title']}”"
            if not single:
                text = f"{row['name'].split('/')[-1]}: {text}"
            line = button(clicked=lambda url=row["url"]: open_page(self, url), flat=True)
            line.add(label(text, hexpand=True))
            line.set_tooltip_text("\n".join(filter(None, [row["name"], text, row["text"]])))
            line.get_accessible().set_name(text)
            self.activity.attach(line, 0, number, 1, 1)
            self.activity.attach(label(words.ago(row["at"]), dim=True), 1, number, 1, 1)
        if not rows:
            self.activity.attach(label("Nothing yet from other people", dim=True), 0, 0, 1, 1)
        self.activity.show_all()
