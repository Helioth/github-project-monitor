"""Axes and colours of the chart: plain calculations, without a screen."""

import math
from datetime import timedelta

from . import history, words

CONTRAST = 3  # between a bar and what is behind it, as recommended for graphics (WCAG 1.4.11)
STEPS = ("day", 1), ("day", 2), ("week", 1), ("week", 2), ("month", 1), ("month", 2), ("month", 3), ("month", 6)


def axis(low, high, most=5):
    """The values written on the vertical axis: whole numbers, in steps of 1, 2 or 5 times a power of ten.

    It starts at 0, unless the numbers are all far from it.
    """
    if low < 0:
        high = max(high, 0)
    elif low < high / 2 or low == high:
        low = 0
    rough = max(1, (high - low) / (most - 1))
    power = 10 ** math.floor(math.log10(rough))
    step = next(factor * power for factor in (1, 2, 5, 10) if factor * power >= rough)
    first = math.floor(low / step)
    last = max(first + 1, math.ceil(high / step))
    return [number * step for number in range(first, last + 1)]


def dates(first, last, room):
    """The days written on the horizontal axis, at most ``room`` of them, as (day, text)."""
    for unit, every in STEPS:
        marks = _marks(first, last, unit, every)
        if len(marks) <= room:
            return marks
    every = 1
    while len(marks := _marks(first, last, "year", every)) > room:
        every += 1
    return marks


def _marks(first, last, unit, every):
    marks, day = [], history.start_of(first, unit)
    while day <= last:
        number = {"month": day.month - 1, "year": day.year}.get(unit, day.toordinal() // (7 if unit == "week" else 1))
        if number % every == 0 and day >= first:
            marks.append((day, _text(day, unit)))
        day = history.next_start(day, unit)
    return marks


def _text(day, unit):
    if unit == "year" or (unit == "month" and day.month == 1):
        return str(day.year)
    return words.MONTHS[day.month - 1] if unit == "month" else words.day(day, year=False)


def position(day, first, last):
    """Where the middle of a day is, from 0 to 1."""
    return ((day - first) / timedelta(days=1) + 0.5) / ((last - first).days + 1)


# ---------------------------------------------------------------------------- colours, as (red, green, blue)


def luminance(colour):
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in colour]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one, other):
    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def mixed(one, other, share):
    """``share`` of the second colour in the first one."""
    return tuple(a + (b - a) * share for a, b in zip(one, other))


def readable(colour, background, ink):
    """The colour of the theme, brought nearer to that of the text until it can be seen."""
    for tenth in range(11):
        found = mixed(colour, ink, tenth / 10)
        if contrast(found, background) >= CONTRAST:
            return found
    return ink
