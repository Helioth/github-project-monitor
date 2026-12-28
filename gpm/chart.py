"""The chart. It draws a “Drawing” of figures.py with the colours of the theme."""

import math

from . import scale, words
from .gtk import Gdk, Gtk, Pango, PangoCairo
from .history import ONE_DAY, days

LEFT, RIGHT, TOP, BOTTOM = 48, 12, 18, 24  # margins, pixels
WIDEST_BAR = 24
LABEL = 64  # pixels for a date
DEFAULT_ACCENT = 0.21, 0.52, 0.89


def rgb(colour):
    return colour.red, colour.green, colour.blue


class Chart(Gtk.DrawingArea):
    """The values are shown under the pointer, or with the arrow keys."""

    def __init__(self):
        super().__init__(can_focus=True, hexpand=True, vexpand=True)
        self.set_size_request(300, 190)
        self.drawing, self.slots = None, []
        self.pointed = None  # number of the bar or of the day that is looked at
        self.add_events(
            Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK | Gdk.EventMask.BUTTON_PRESS_MASK
        )
        self.connect("draw", self._draw)
        self.connect("motion-notify-event", self._moved)
        self.connect("leave-notify-event", lambda *_: self._point(None))
        self.connect("focus-out-event", lambda *_: self._point(None))
        self.connect("button-press-event", lambda *_: self.grab_focus())
        self.connect("key-press-event", self._key)
        self.connect("style-updated", lambda *_: self.queue_draw())

    def show_drawing(self, drawing, description):
        self.drawing, before = drawing, self.slots
        self.slots = [(bar.first, bar.last) for bar in drawing.bars] or [
            (day, day) for day in days(drawing.first, drawing.last)
        ]
        if self.slots != before:
            self.pointed = None
        self.releases = {}
        for day, name in drawing.marks:
            self.releases.setdefault(day, []).append(name)
        self.get_accessible().set_name(description)
        self.queue_draw()

    # ------------------------------------------------------------------------ geometry

    def _x(self, day, side=0):
        """The middle of a day, or one of its sides (−0.5 or 0.5)."""
        drawing, width = self.drawing, self.get_allocated_width() - LEFT - RIGHT
        length = (drawing.last - drawing.first).days + 1
        return LEFT + width * (scale.position(day, drawing.first, drawing.last) + side / length)

    def _y(self, value):
        height = self.get_allocated_height() - TOP - BOTTOM
        low, high = self.ticks[0], self.ticks[-1]
        return TOP + height * (1 - (value - low) / (high - low))

    # ------------------------------------------------------------------------ drawing

    def _draw(self, _widget, cairo):
        if not self.drawing:
            return
        self._choose_colours()
        if self.drawing.empty:
            self._write_empty(cairo)
            return
        self.ticks = self._axis()
        self._draw_axes(cairo)
        self._draw_gaps(cairo)
        self._draw_releases(cairo)
        if self.pointed is not None:
            first, last = self.slots[self.pointed]
            left = self._x(first, -0.5)
            cairo.set_source_rgba(*self.ink, 0.08)
            cairo.rectangle(left, TOP, max(1, self._x(last, 0.5) - left), self._y(self.ticks[0]) - TOP)
            cairo.fill()
        if self.drawing.line:
            self._draw_line(cairo)
        else:
            self._draw_bars(cairo)
        if self.pointed is not None:
            self._draw_note(cairo)

    def _axis(self):
        """A total is drawn between its lowest and highest values, and what happens each day from 0."""
        values = self.drawing.line.values() or [bar.value for bar in self.drawing.bars if bar.value is not None]
        return (
            scale.axis(min(values), max(values))
            if self.drawing.line
            else scale.axis(min(0, 0, *values), max(0, 1, *values))
        )

    def _choose_colours(self):
        style = self.get_style_context()
        self.ink = rgb(style.get_color(style.get_state()))
        found, background = style.lookup_color("theme_bg_color")
        light = scale.luminance(self.ink) < 0.5
        self.background = rgb(background) if found else (1, 1, 1) if light else (0.15, 0.15, 0.15)
        found, accent = style.lookup_color("theme_selected_bg_color")
        self.accent = scale.readable(rgb(accent) if found else DEFAULT_ACCENT, self.background, self.ink)

    def _text(self, text, bold=False, size=0.85, width=None):
        layout = self.create_pango_layout(text)
        font = self.get_pango_context().get_font_description().copy()
        font.set_size(int(font.get_size() * size))
        if bold:
            font.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(font)
        if width:
            layout.set_width(int(width * Pango.SCALE))
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        return layout

    def _write(self, cairo, layout, x, y, strength=0.75):
        cairo.set_source_rgba(*self.ink, strength)
        cairo.move_to(x, y)
        PangoCairo.show_layout(cairo, layout)

    def _write_empty(self, cairo):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        layout = self._text(self.drawing.empty, size=1, width=min(420, width - 24))
        layout.set_alignment(Pango.Alignment.CENTER)
        box = layout.get_pixel_extents()[1]
        self._write(cairo, layout, (width - min(420, width - 24)) / 2, (height - box.height) / 2)

    def _draw_axes(self, cairo):
        right = self.get_allocated_width() - RIGHT
        cairo.set_line_width(1)
        for tick in self.ticks:
            y = math.floor(self._y(tick)) + 0.5
            cairo.set_source_rgba(*self.ink, 0.35 if tick == self.ticks[0] else 0.12)
            cairo.move_to(LEFT, y)
            cairo.line_to(right, y)
            cairo.stroke()
            layout = self._text(f"{tick:,}")
            box = layout.get_pixel_extents()[1]
            self._write(cairo, layout, LEFT - 6 - box.width, y - box.height / 2)
        room = max(2, (right - LEFT) // LABEL)
        for day, text in scale.dates(self.drawing.first, self.drawing.last, room):
            x, layout = self._x(day), self._text(text)
            width = layout.get_pixel_extents()[1].width
            self._write(cairo, layout, max(0, min(x - width / 2, right + RIGHT - width)), self._y(self.ticks[0]) + 5)

    def _draw_gaps(self, cairo):
        """Hatched: nothing is known there, which is not the same as nothing happened."""
        bottom = self._y(self.ticks[0])
        for first, last in self.drawing.gaps:
            left, right = self._x(first, -0.5), self._x(last, 0.5)
            cairo.save()
            cairo.rectangle(left, TOP, right - left, bottom - TOP)
            cairo.clip()
            cairo.set_source_rgba(*self.ink, 0.1)
            cairo.set_line_width(1)
            for x in range(int(left - bottom), int(right), 8):
                cairo.move_to(x, bottom)
                cairo.line_to(x + bottom - TOP, TOP)
            cairo.stroke()
            cairo.restore()
            layout = self._text("no data")
            box = layout.get_pixel_extents()[1]
            if box.width + 12 < right - left:
                x, y = (left + right - box.width) / 2, (TOP + bottom - box.height) / 2
                cairo.set_source_rgb(*self.background)
                cairo.rectangle(x - 5, y - 2, box.width + 10, box.height + 4)
                cairo.fill()
                self._write(cairo, layout, x, y)

    def _draw_releases(self, cairo):
        bottom = self._y(self.ticks[0])
        for day in self.releases:
            x = self._x(day)
            cairo.set_source_rgba(*self.ink, 0.3)
            cairo.set_line_width(1)
            cairo.move_to(x, TOP - 4)
            cairo.line_to(x, bottom)
            cairo.stroke()
            cairo.set_source_rgba(*self.ink, 0.75)
            cairo.move_to(x - 4, TOP - 12)
            cairo.line_to(x + 4, TOP - 12)
            cairo.line_to(x, TOP - 5)
            cairo.close_path()
            cairo.fill()

    def _draw_bars(self, cairo):
        bottom = self._y(max(0, self.ticks[0]))
        for bar in self.drawing.bars:
            if not bar.value:
                continue
            left, right = self._x(bar.first, -0.5), self._x(bar.last, 0.5)
            width = min(WIDEST_BAR, max(1, right - left - (2 if right - left > 4 else 0)))
            middle, top = (left + right) / 2, self._y(bar.value)
            radius = min(3, width / 2, abs(bottom - top))
            cairo.set_source_rgba(*self.accent, 1 if bar.complete else 0.5)
            if bar.value < 0:
                cairo.rectangle(middle - width / 2, bottom, width, top - bottom)
            else:
                cairo.move_to(middle - width / 2, bottom)
                cairo.arc(middle - width / 2 + radius, top + radius, radius, math.pi, 1.5 * math.pi)
                cairo.arc(middle + width / 2 - radius, top + radius, radius, 1.5 * math.pi, 0)
                cairo.line_to(middle + width / 2, bottom)
                cairo.close_path()
            cairo.fill()

    def _draw_line(self, cairo):
        bottom = self._y(self.ticks[0])
        for partial, run in self._runs():
            points = [(self._x(day), self._y(self.drawing.line[day])) for day in run]
            if len(points) == 1:
                cairo.set_source_rgba(*self.accent, 0.5 if partial else 1)
                cairo.arc(*points[0], 3, 0, 2 * math.pi)
                cairo.fill()
                continue
            cairo.new_path()  # a text that was drawn leaves its own point
            for x, y in points:
                cairo.line_to(x, y)
            outline = cairo.copy_path()
            cairo.line_to(points[-1][0], bottom)
            cairo.line_to(points[0][0], bottom)
            cairo.close_path()
            cairo.set_source_rgba(*self.accent, 0.05 if partial else 0.12)
            cairo.fill()
            cairo.append_path(outline)
            cairo.set_source_rgba(*self.accent, 0.6 if partial else 1)
            cairo.set_dash([5, 4] if partial else [])
            cairo.set_line_width(2)
            cairo.stroke()
            cairo.set_dash([])

    def _runs(self):
        """The line in pieces, cut where days are missing: (whether a repository is missing, its days)."""
        runs = []
        for day in sorted(self.drawing.line):
            partial, before = day in self.drawing.partial, runs[-1][1][-1] if runs else None
            if before == day - ONE_DAY:
                if runs[-1][0] != partial:
                    runs.append((partial, [before]))
                runs[-1][1].append(day)
            else:
                runs.append((partial, [day]))
        return runs

    # ------------------------------------------------------------------------ value under the pointer

    def note(self):
        """What is said of the bar or of the day that is looked at, line by line."""
        first, last = self.slots[self.pointed]
        value = self.drawing.line.get(first) if self.drawing.line else self.drawing.bars[self.pointed].value
        unknown = "Unknown" if first < self.drawing.last - 2 * ONE_DAY else "Not known yet"
        lines = [unknown if value is None else words.number(value), words.span(first, last)]
        if value is not None and self.drawing.averaged and first != last:
            lines.append("average per day")
        known = self.drawing.known.get(first) if self.drawing.line else self.drawing.bars[self.pointed].known
        if value is not None and known < self.drawing.repositories:
            lines.append(f"{known} of {self.drawing.repositories} repositories")
        elif value is not None and self.drawing.bars and not self.drawing.bars[self.pointed].complete:
            lines.append("not complete, or not final yet")
        names = [name for day in days(first, last) for name in self.releases.get(day, [])]
        lines += [f"▾ {name}" for name in names[:4]]
        return lines + ([f"▾ and {len(names) - 4} more"] if len(names) > 4 else [])

    def _draw_note(self, cairo):
        head, *rest = self.note()
        layouts = [self._text(head, bold=True, size=1), *(self._text(line) for line in rest)]
        boxes = [layout.get_pixel_extents()[1] for layout in layouts]
        width, height = max(box.width for box in boxes) + 16, sum(box.height for box in boxes) + 12
        first, last = self.slots[self.pointed]
        middle = (self._x(first) + self._x(last)) / 2
        x = middle + 14 if middle + 14 + width < self.get_allocated_width() else middle - 14 - width
        x, y = max(0, x), TOP + 4
        cairo.set_source_rgb(*self.background)
        cairo.rectangle(x, y, width, height)
        cairo.fill_preserve()
        cairo.set_source_rgba(*self.ink, 0.35)
        cairo.set_line_width(1)
        cairo.stroke()
        y += 6
        for layout, box in zip(layouts, boxes):
            self._write(cairo, layout, x + 8, y, 0.95)
            y += box.height

    def _moved(self, _widget, event):
        if not self.drawing or self.drawing.empty:
            return
        found = [
            n for n, (first, last) in enumerate(self.slots) if self._x(first, -0.5) <= event.x < self._x(last, 0.5)
        ]
        self._point(found[0] if found else None)

    def _key(self, _widget, event):
        step = {Gdk.KEY_Left: -1, Gdk.KEY_Right: 1}.get(event.keyval)
        if not step or not self.drawing or self.drawing.empty:
            return False
        start = self.pointed if self.pointed is not None else len(self.slots) - (step > 0)
        self._point(max(0, min(len(self.slots) - 1, start + step)))
        self.get_accessible().set_description(", ".join(self.note()))
        return True

    def _point(self, number):
        if number != self.pointed:
            self.pointed = number
            self.queue_draw()
