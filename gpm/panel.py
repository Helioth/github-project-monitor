"""The right side of the window: figures, chart, origins and activity of one repository or of all."""

from datetime import date, timedelta

from . import clones, figures, words
from .chart import Chart
from .gtk import Gdk, Gtk, Pango
from .queries import CAN_PUSH
from .widgets import box, button, changed, clear, escape, in_background, label, menu, open_on_github, say

LISTED = 6  # lines in each list below the chart
MORE = "More ▾"
VERBS = {"issue": "opened", "pull": "proposed", "comment": "commented on", "review": "reviewed"}


class Tile(Gtk.RadioButton):
    """A figure of the period; clicking it shows its chart."""

    def __init__(self, group, title):
        super().__init__(group=group, draw_indicator=False)
        # The number is never cut. With the first title, it gives the width, thus how many tiles there are in a row
        self.value, self.note = label(ellipsize=Pango.EllipsizeMode.NONE), label(dim=True, max_width_chars=1)
        self.title = label(f"<small>{title}</small>", markup=True, dim=True, max_width_chars=len(title))
        self.add(box(self.title, self.value, self.note, vertical=True, spacing=0, margin_top=2, margin_bottom=2))

    def show_figure(self, figure, title=""):
        self.title.set_markup(f"<small>{title or self.title.get_text()}</small>")
        self.value.set_markup(f"<span size='x-large' weight='bold'>{figure.value}</span>")
        self.note.set_markup(f"<small>{escape(' · '.join(filter(None, [figure.change, figure.note])))}</small>")
        self.set_tooltip_text(figure.help)


class Panel(Gtk.ScrolledWindow):
    def __init__(self, actions):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.store, self.actions = None, actions  # the history is given once it is open
        self.repositories, self.period, self.today = [], "30", None
        self.metric, self.unit = "views", None
        self.folder = self.pulling = None  # the clone that is shown, and the one that is being updated
        self.filling = False
        content = box(vertical=True, spacing=8, margin=10, margin_top=4)
        for widget in (self._make_heading(), self._make_tiles()):
            content.pack_start(widget, False, False, 0)
        content.pack_start(self._make_chart(), True, True, 0)
        content.pack_start(self._make_lists(), False, False, 0)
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
        rows = Gtk.FlowBox(homogeneous=True, column_spacing=4, row_spacing=4, selection_mode=Gtk.SelectionMode.NONE)
        rows.set_max_children_per_line(len(figures.MAIN) + 1)
        self.tiles, group = {}, None
        for key in figures.MAIN:
            tile = Tile(group, figures.METRICS[key].name)
            group = group or tile
            tile.connect("toggled", self._tile_chosen, key)
            self.tiles[key] = tile
            rows.add(tile)
        self.others = menu(
            *((metric.name, lambda key=key: self._choose(key)) for key, metric in figures.METRICS.items()
              if key not in figures.MAIN)
        )  # fmt: skip
        self.others.connect("deactivate", lambda _: self._mark_tile())  # maybe nothing was chosen
        self.more = Tile(group, MORE)
        self.more.connect("clicked", self._more_clicked)
        rows.add(self.more)
        for child in rows.get_children():  # what GTK puts around each tile
            child.set_can_focus(False)
            child.get_style_context().add_class("tile")
        return rows

    def _make_chart(self):
        self.title, self.note = label(), label(dim=True, hexpand=True)
        self.units = Gtk.ComboBoxText(tooltip_text="How the days are grouped")
        self.units.get_accessible().set_name("How the days are grouped")
        self.units.connect("changed", self._unit_chosen)
        self.chart = Chart()
        return box(box(self.title, self.note, self.units), self.chart, vertical=True, spacing=4)

    def _make_lists(self):
        self.referrers, self.pages, self.activity = (Gtk.Grid(column_spacing=10, row_spacing=3) for _ in range(3))
        self.traffic = Gtk.Box(spacing=16, homogeneous=True)
        self.dates = {}
        for title, kind, grid in (
            ("Referring sites", "referrer", self.referrers), ("Popular pages", "page", self.pages),
        ):  # fmt: skip
            self.dates[kind] = label(dim=True)
            heading = box(label(f"<b>{title}</b>", markup=True), self.dates[kind], spacing=10)
            self.traffic.pack_start(box(heading, grid, vertical=True, spacing=4), True, True, 0)
        activity = box(label("<b>Recent activity</b>", markup=True), self.activity, vertical=True, spacing=4)
        return box(self.traffic, activity, vertical=True, spacing=10)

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
        folders = self.actions.folders(self.single)
        self.folder = folders[0] if folders else None
        if changed(self.clone, [self.single.name, folders, text, [name for name, _ in others]]):
            self.open_button.set_label(text)
            if getattr(self, "opening", None):
                self.open_button.disconnect(self.opening)
            self.opening = self.open_button.connect("clicked", lambda *_: action())
            self.open_menu.set_popup(menu(*others))
            self.open_menu.set_visible(bool(others))
            self.pull.hide()
            self._show_clone_text("reading its state…" if folders else "")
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
        self.clone_text.set_tooltip_text(f"{self.folder}\n{text}" if text else None)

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
        if tile.get_active() and not self.filling:
            self._choose(key)

    def _more_clicked(self, tile):
        """Choosing it by a click opens the list of the other figures; so does another click."""
        if tile.get_active() and not self.filling:  # GTK also tells it when another tile is chosen
            event = Gtk.get_current_event()
            self.others.popup_at_widget(tile, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, event)

    def _mark_tile(self):
        """The tile of the metric that is drawn; the last one stands for all those that have none."""
        self.filling = True
        self.tiles.get(self.metric, self.more).set_active(True)
        self.filling = False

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
        figure = figures.figure(self.repositories, self.metric, self.period, self.today)
        self._mark_tile()
        if self.metric in self.tiles:
            names = [figures.METRICS[key].name for key in figures.METRICS if key not in figures.MAIN]
            self.more.show_figure(figures.Figure(None, "", note=f"{len(names)} others", help="\n".join(names)), MORE)
        else:
            self.more.show_figure(figure, f"{figures.METRICS[self.metric].name} ▾")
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
        self.note.set_text("" if drawing.empty else figure.note)
        self.note.set_tooltip_text(figure.help)
        text = " ".join(filter(None, [figure.value, figure.change, f"({figure.note})" if figure.note else ""]))
        self.chart.show_drawing(drawing, f"{drawing.title}, {figures.PERIODS[self.period]}: {text}")

    # ------------------------------------------------------------------------ lists

    def _show_sources(self, single):
        self.traffic.set_visible(bool(single) and (single.refused or not single.row["no_traffic"]))
        for kind, grid in (("referrer", self.referrers), ("page", self.pages)):
            clear(grid)
            rows = self.store.sources(single.id, kind)[:LISTED] if single else []
            read = self.store.sources_read(single.id, kind) if single else ""
            recent = read >= (self.today - timedelta(days=figures.FRESH)).isoformat()
            period = (
                "last 14 days" if recent else f"14 days before {words.day(date.fromisoformat(read))}" if read else ""
            )
            self.dates[kind].set_text(period)
            self.dates[kind].set_tooltip_text(f"Read on {words.day(date.fromisoformat(read))}" if read else None)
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
                grid.attach(label(f"Nothing in the {period}" if read else "Not known yet", dim=True), 0, 0, 1, 1)
            grid.show_all()

    def _show_activity(self, repositories, single):
        numbers = ",".join(str(repository.id) for repository in repositories)
        rows = self.store.rows(
            f"SELECT events.*, name FROM events JOIN repositories ON id = repository WHERE repository IN ({numbers})"
            " ORDER BY at DESC LIMIT ?",
            LISTED,
        )
        read = any(repository.row["permission"] in (*CAN_PUSH, None) for repository in repositories)
        if not changed(self.activity, [bool(single), read, [(tuple(row), words.ago(row["at"])) for row in rows]]):
            return
        clear(self.activity)
        for number, row in enumerate(rows):
            text = f"{row['actor']} {VERBS[row['kind']]} “{row['title']}”"
            if not single:
                text = f"{row['name'].split('/')[-1]}: {text}"
            line = button(clicked=lambda url=row["url"]: open_on_github(self, url), flat=True)
            line.add(label(text, hexpand=True))
            line.set_tooltip_text("\n".join(filter(None, [row["name"], text, row["text"]])))
            line.get_accessible().set_name(text)
            self.activity.attach(line, 0, number, 1, 1)
            self.activity.attach(label(words.ago(row["at"]), dim=True), 1, number, 1, 1)
        if not rows:
            text = "Nothing yet from other people" if read else "It is read in the repositories that you maintain only"
            self.activity.attach(label(text, dim=True), 0, 0, 1, 1)
        self.activity.show_all()
