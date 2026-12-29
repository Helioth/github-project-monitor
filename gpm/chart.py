"""The chart. It draws a “Drawing” of figures.py with the colours of the theme."""

import itertools
import math

from . import scale, words
from .gtk import Gdk, Gtk, Pango, PangoCairo
from .history import ONE_DAY, days
from .widgets import colours

WIDTH, HEIGHT = 300, 100  # smallest size, pixels
LEFT, RIGHT, TOP, BOTTOM = 48, 12, 18, 24  # smallest margins: the texts may need larger ones
WIDEST_BAR = 24
LABEL = 64  # pixels for a date, or more if it is wider
APART = 9  # pixels between what is said of the number and the releases, with a line in their middle
ROOMS = (8, 4), (6, 3), (5, 2), (4, 1), (3, 0), (2, 0), (1, 0), (0, 0)  # repositories and releases that are named


class Chart(Gtk.DrawingArea):
    """The values are shown under the pointer, or with the arrow keys."""

    def __init__(self):
        super().__init__(can_focus=True, hexpand=True, vexpand=True)
        self.set_size_request(WIDTH, HEIGHT)
        self.drawing, self.slots = None, []
        self.left, self.top, self.bottom = LEFT, TOP, BOTTOM
        self.below = 5  # from the lowest line of the axis to the dates
        self.covered = None  # the place of what is said under the pointer: left, top, right and bottom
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
        sentence = self.drawing.empty if self.drawing else ""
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
        if drawing.empty != sentence:
            self.queue_resize()
        self.queue_draw()

    # ------------------------------------------------------------------------ geometry

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_get_preferred_height_for_width(self, width):
        """Higher if the letters are large, or if the sentence that takes the place of the chart needs it."""
        height = max(HEIGHT, 8 * self._text("0").get_pixel_size()[1])  # what is said under the pointer
        if self.drawing and self.drawing.empty:
            height = max(height, self._sentence(width).get_pixel_size()[1] + 2)
        return height, height

    def _arrange(self):
        """The axes, with their texts, and the margins that these need."""
        width, height, line = (
            self.get_allocated_width(),
            self.get_allocated_height(),
            self._text("0").get_pixel_size()[1],
        )
        number, date = (self._text(text).get_pixel_extents()[0] for text in ("0,000", "30 Feb Jul"))
        low = number.y + number.height - line / 2  # half of the lowest number is below its line, where a date may be
        self.below = max(5, math.ceil(low) - date.y + 1)
        self.top, self.bottom = max(TOP, line // 2 + 1), max(BOTTOM, self.below + line + 2)
        for most in range(5, 1, -1):  # fewer numbers if they would touch each other
            self.ticks = self._axis(most)
            if (len(self.ticks) - 1) * line <= height - self.top - self.bottom:
                break
        self.numbers = [self._text(f"{tick:,}") for tick in self.ticks]
        self.left = max(LEFT, max(number.get_pixel_size()[0] for number in self.numbers) + 8)
        room = max(2, (width - RIGHT - self.left) // LABEL)
        while True:  # and fewer dates
            self.dates = self._dates(room)
            ends = [x + text.get_pixel_size()[0] + 4 for x, text in self.dates]
            if room == 1 or all(end <= x for end, (x, _) in zip(ends, self.dates[1:])):
                break
            widest = max(end - x for end, (x, _) in zip(ends, self.dates))
            room = max(1, min(room - 1, int((width - RIGHT - self.left) // widest)))

    def _dates(self, room):
        """What is written below, as (left side, text)."""
        found = []
        for day, text in scale.dates(self.drawing.first, self.drawing.last, room):
            layout = self._text(text)
            ink, box = layout.get_pixel_extents()
            width = max(box.width, ink.x + ink.width)
            found.append((max(0, min(self._x(day) - box.width / 2, self.get_allocated_width() - width)), layout))
        return found

    def _x(self, day, side=0):
        """The middle of a day, or one of its sides (−0.5 or 0.5)."""
        drawing, width = self.drawing, self.get_allocated_width() - self.left - RIGHT
        length = (drawing.last - drawing.first).days + 1
        return self.left + width * (scale.position(day, drawing.first, drawing.last) + side / length)

    def _y(self, value):
        height = self.get_allocated_height() - self.top - self.bottom
        low, high = self.ticks[0], self.ticks[-1]
        return self.top + height * (1 - (value - low) / (high - low))

    # ------------------------------------------------------------------------ drawing

    def _draw(self, _widget, cairo):
        if not self.drawing:
            return
        self._choose_colours()
        if self.drawing.empty:
            layout = self._sentence(self.get_allocated_width())
            middle = (self.get_allocated_width() - layout.get_width() / Pango.SCALE) / 2
            self._write(cairo, layout, middle, (self.get_allocated_height() - layout.get_pixel_size()[1]) / 2)
            return
        self._arrange()
        note = self._place_note() if self.pointed is not None else None
        self.covered = note[1] if note else None
        self._draw_axes(cairo)
        self._draw_gaps(cairo)
        self._draw_releases(cairo)
        if self.pointed is not None:
            first, last = self.slots[self.pointed]
            left = self._x(first, -0.5)
            cairo.set_source_rgba(*self.ink, 0.08)
            cairo.rectangle(left, self.top, max(1, self._x(last, 0.5) - left), self._y(self.ticks[0]) - self.top)
            cairo.fill()
        if self.drawing.line:
            self._draw_line(cairo)
        else:
            self._draw_bars(cairo)
        if note:
            self.covered = None
            self._draw_note(cairo, *note)

    def _axis(self, most):
        """A total is drawn between its lowest and highest values, and what happens each day from 0."""
        values = self.drawing.line.values() or [bar.value for bar in self.drawing.bars if bar.value is not None]
        return (
            scale.axis(min(values), max(values), most)
            if self.drawing.line
            else scale.axis(min(0, 0, *values), max(0, 1, *values), most)
        )

    def _choose_colours(self):
        self.ink, self.background, self.accent = colours(self, "theme_bg_color", self.get_state_flags())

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

    def _is_covered(self, layout, x, y):
        """Whether what is said under the pointer is over a text: half a number could be read as another one."""
        if not self.covered:
            return False
        (left, top, right, bottom), (width, height) = self.covered, layout.get_pixel_size()
        return x < right and left < x + width and y < bottom and top < y + height

    def _write(self, cairo, layout, x, y, strength=0.75):
        if self._is_covered(layout, x, y):
            return
        cairo.set_source_rgba(*self.ink, strength)
        cairo.move_to(x, y)
        PangoCairo.show_layout(cairo, layout)

    def _sentence(self, width):
        """Why there is nothing to draw."""
        layout = self._text(self.drawing.empty, size=1, width=min(420, max(WIDTH, width) - 24))
        layout.set_alignment(Pango.Alignment.CENTER)
        return layout

    def _draw_axes(self, cairo):
        right = self.get_allocated_width() - RIGHT
        cairo.set_line_width(1)
        for tick, layout in zip(self.ticks, self.numbers):
            y = math.floor(self._y(tick)) + 0.5
            cairo.set_source_rgba(*self.ink, 0.35 if tick == self.ticks[0] else 0.12)
            cairo.move_to(self.left, y)
            cairo.line_to(right, y)
            cairo.stroke()
            box = layout.get_pixel_extents()[1]
            self._write(cairo, layout, self.left - 6 - box.width, y - box.height / 2)
        for x, layout in self.dates:
            self._write(cairo, layout, x, self._y(self.ticks[0]) + self.below)

    def _draw_gaps(self, cairo):
        """Hatched: nothing is known there, which is not the same as nothing happened."""
        bottom = self._y(self.ticks[0])
        for first, last in self.drawing.gaps:
            left, right = self._x(first, -0.5), self._x(last, 0.5)
            cairo.save()
            cairo.rectangle(left, self.top, right - left, bottom - self.top)
            cairo.clip()
            cairo.set_source_rgba(*self.ink, 0.1)
            cairo.set_line_width(1)
            for x in range(int(left - bottom), int(right), 8):
                cairo.move_to(x, bottom)
                cairo.line_to(x + bottom - self.top, self.top)
            cairo.stroke()
            cairo.restore()
            layout = self._text("no data")
            box = layout.get_pixel_extents()[1]
            x, y = (left + right - box.width) / 2, (self.top + bottom - box.height) / 2
            if box.width + 12 < right - left and not self._is_covered(layout, x, y):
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
            cairo.move_to(x, self.top - 4)
            cairo.line_to(x, bottom)
            cairo.stroke()
            cairo.set_source_rgba(*self.ink, 0.75)
            cairo.move_to(x - 4, self.top - 12)
            cairo.line_to(x + 4, self.top - 12)
            cairo.line_to(x, self.top - 5)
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

    def note(self, repositories=8, releases=4):
        """What is said of the bar or of the day that is looked at, with at most so many repositories and releases.

        Returns (lines, lines of the releases): these are something else than the number, and look like it.
        """
        first, last = self.slots[self.pointed]
        value = self.drawing.line.get(first) if self.drawing.line else self.drawing.bars[self.pointed].value
        unknown = "unknown" if first < self.drawing.last - 2 * ONE_DAY else "not known yet"
        number = unknown if value is None else words.number(value)
        lines = [f"{self.drawing.title}: {number}", words.span(first, last)]
        if value is not None and self.drawing.averaged and first != last:
            lines.append("average per day")
        known = self.drawing.known.get(first) if self.drawing.line else self.drawing.bars[self.pointed].known
        if value is not None and known < self.drawing.repositories:
            lines.append(f"{known} of {self.drawing.repositories} repositories known")
        elif value is not None and self.drawing.bars and not self.drawing.bars[self.pointed].complete:
            lines.append("not complete, or not final yet")
        shown, others = _shared(self.drawing.detail(first), repositories)
        lines += [f"{name}: {words.number(part)}{' (not known this day)' * (not read)}" for name, part, read in shown]
        if shown and others:
            lines.append(f"{len(others)} others: {words.number(sum(part for _, part, _ in others))}")
        names = [name for day in days(first, last) for name in self.releases.get(day, [])]
        if not names:
            return lines, []
        shown, others = _shared(names, releases)
        more = [f"and {len(others)} more"] if shown and others else []
        when = "this day" if first == last else "in these days"
        return lines, [f"▾ {words.plural(len(names), 'release')} published {when}", *shown, *more]

    def _note_layouts(self):
        """The same in lines that leave the axes free if possible: wrapped, and with fewer names if they are many.

        Returns (those of the number, those of the releases).
        """
        width, height = self.get_allocated_width() - 18, self.get_allocated_height() - 14
        rooms = ((width - int(self.left), height - self.bottom), (width, height - self.bottom), (width, height))
        for (widest, highest), most in itertools.product(rooms, ROOMS):
            (head, *lines), releases = self.note(*most)
            layouts = [self._text(head, bold=True, size=1), *map(self._text, lines)]
            published = [self._text(line, bold=not n) for n, line in enumerate(releases)]
            for layout in layouts + published:
                if layout.get_pixel_size()[0] > widest:
                    layout.set_width(widest * Pango.SCALE)
                    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
                    if layout in published[1:]:  # the name of a release may be very long
                        layout.set_ellipsize(Pango.EllipsizeMode.END)
            if _height(layouts, published) <= highest:
                break
        return layouts, published

    def _place_note(self):
        layouts = self._note_layouts()
        width = max(layout.get_pixel_size()[0] for layout in itertools.chain(*layouts)) + 16
        height = _height(*layouts) + 12
        first, last = self.slots[self.pointed]
        middle = (self._x(first) + self._x(last)) / 2
        right, low = self.get_allocated_width() - 1 - width, self.get_allocated_height() - self.bottom - height
        x = middle + 14 if middle + 14 <= right else middle - 14 - width
        x, y = x if x >= self.left else max(1, right), max(1, min(self.top + 4, low))
        return layouts, (x, y, x + width, y + height)

    def _draw_note(self, cairo, layouts, place):
        x, y, right, bottom = place
        cairo.set_source_rgb(*self.background)
        cairo.rectangle(x, y, right - x, bottom - y)
        cairo.fill_preserve()
        cairo.set_source_rgba(*self.ink, 0.35)
        cairo.set_line_width(1)
        cairo.stroke()
        y += 6
        for part in filter(None, layouts):
            if part is layouts[1]:
                cairo.set_source_rgba(*self.ink, 0.35)
                cairo.move_to(x + 8, y + APART // 2 + 0.5)
                cairo.line_to(right - 8, y + APART // 2 + 0.5)
                cairo.stroke()
                y += APART
            for layout in part:
                self._write(cairo, layout, x + 8, y, 0.95)
                y += layout.get_pixel_size()[1]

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
        self.get_accessible().set_description(", ".join(itertools.chain(*self.note())))
        return True

    def _point(self, number):
        if number != self.pointed:
            self.pointed = number
            self.queue_draw()


def _height(layouts, published):
    return sum(layout.get_pixel_size()[1] for layout in layouts + published) + APART * bool(published)


def _shared(names, most):
    """The first ones, and the others. A single other one is named: to count it would take as much room."""
    most += bool(most) and len(names) == most + 1
    return names[:most], names[most:]
