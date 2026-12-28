"""Calculations on the history. Nothing here reads a file, the network or the clock.

A series is a dictionary {day: number}. A day that is not in it is unknown, which is not zero.
Days are those of GitHub, in UTC.
"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta

ONE_DAY = timedelta(days=1)
ENOUGH = 0.9  # share of the days that must be known to compare two periods
RECENT = 5  # days: beyond, the last known figures say nothing about the present
UNITS = "day", "week", "month", "year"


def days(first, last):
    """Every day from the first to the last, both included."""
    return [first + timedelta(days=number) for number in range((last - first).days + 1)]


def last_final_day(read_at):
    """GitHub still corrects a day for a while: it is final once read a full day after its end."""
    return datetime.fromisoformat(read_at[:19]).date() - 2 * ONE_DAY


# ---------------------------------------------------------------------------- series


def stock(counted, gained=None, lost=None, born=None, complete_until=None):
    """A running total, day after day.

    ``counted`` holds the totals read on some days: they win. The other days follow the dated events
    since the creation (``born``), if these events were read (up to ``complete_until``).
    """
    recovered = bool(born and complete_until)
    if not counted and not recovered:
        return {}
    first = min([*counted, *([born] if recovered else [])])
    last = max([*counted, *([complete_until] if recovered else [])])
    series, total = {}, 0
    for day in days(first, last):
        if day in counted:
            total = counted[day]
        elif recovered and day <= complete_until and total is not None:
            total += (gained or {}).get(day, 0) - (lost or {}).get(day, 0)
        else:
            total = None  # unknown until the next count
            continue
        series[day] = total
    return series


def added_stocks(several):
    """The sum of several running totals. One that is not known on a day counts for its last value."""
    known = [series for series in several if series]
    current, result = {}, {}
    for day in sorted(set().union(*known)):
        current.update((index, series[day]) for index, series in enumerate(known) if day in series)
        result[day] = sum(current.values())
    return result


# ---------------------------------------------------------------------------- figures of a period


@dataclass(frozen=True)
class Total:
    value: int  # sum of the known days
    known: int  # number of known days
    days: int  # number of days of the period


def total(series, first, last):
    found = [series[day] for day in days(first, last) if day in series]
    return Total(sum(found), len(found), (last - first).days + 1)


def change(series, first, last):
    """How much a running total moved in a period, or since its first known day in this period."""
    inside = [day for day in days(first - ONE_DAY, last) if day in series]
    return series[inside[-1]] - series[inside[0]] if inside else None


@dataclass(frozen=True)
class Comparison:
    now: int
    before: int
    last: date  # last day of the present period


def compare(series, provisional, length, today):
    """The last ``length`` final days and as many days before, or None if too many are unknown."""
    final = {day: number for day, number in series.items() if day not in provisional}
    if not final or max(final) < today - RECENT * ONE_DAY:
        return None
    last = max(final)
    now = total(final, last - (length - 1) * ONE_DAY, last)
    before = total(final, last - (2 * length - 1) * ONE_DAY, last - length * ONE_DAY)
    if min(now.known, before.known) < ENOUGH * length:
        return None
    return Comparison(now.value, before.value, last)


# ---------------------------------------------------------------------------- what the chart draws


@dataclass(frozen=True)
class Bucket:
    """A day, a week, a month or a year of the chart."""

    first: date
    last: date
    value: "float | None"  # None is unknown
    complete: bool  # every day is known and final


def start_of(day, unit):
    if unit == "week":
        return day - timedelta(days=day.weekday())
    if unit == "month":
        return day.replace(day=1)
    return day.replace(month=1, day=1) if unit == "year" else day


def next_start(start, unit):
    if unit in ("day", "week"):
        return start + (ONE_DAY if unit == "day" else 7 * ONE_DAY)
    return start_of(start + timedelta(days=31 if unit == "month" else 366), unit)


def intervals(first, last, unit):
    """The days, weeks, months or years of a period, cut at its ends."""
    found, start = [], start_of(first, unit)
    while start <= last:
        following = next_start(start, unit)
        found.append((max(start, first), min(following - ONE_DAY, last)))
        start = following
    return found


def flow_buckets(series, provisional, born, first, last, unit, averaged=False):
    """Sums, or averages per day for what cannot be summed, such as unique visitors."""
    result = []
    for start, end in intervals(first, last, unit):
        expected = days(max(start, born), end)  # nothing can be missing before the creation
        found = [series[day] for day in expected if day in series]
        value = None
        if found:
            value = sum(found) / len(found) if averaged else sum(found)
        complete = len(found) == len(expected) and not any(day in provisional for day in expected)
        result.append(Bucket(start, end, value, complete))
    return result


def gain_buckets(series, born, first, last, unit):
    """What a running total gained in each interval, from the last total known before it."""
    known, result = sorted(series), []
    for start, end in intervals(first, last, unit):
        position = bisect_left(known, start)
        inside = known[position : bisect_right(known, end)]
        before = known[position - 1] if position else None
        from_zero = not before and inside[:1] == [born]
        value = None
        if inside and (before or from_zero or len(inside) > 1):
            value = series[inside[-1]] - (0 if from_zero else series[before or inside[0]])
        complete = inside[-1:] == [end] and (before == start - ONE_DAY or from_zero)
        result.append(Bucket(start, end, value, complete or end < born))
    return result


def summed(several):
    """The buckets of several repositories, added one by one."""
    result = []
    for group in zip(*several):
        values = [bucket.value for bucket in group if bucket.value is not None]
        complete = all(bucket.complete for bucket in group)
        result.append(Bucket(group[0].first, group[0].last, sum(values) if values else None, complete))
    return result


def unknown_ranges(known, first, last):
    """The runs of days that are not in ``known``, as (first, last)."""
    ranges, start = [], None
    for day in days(first, last):
        if day not in known:
            start = start or day
        elif start:
            ranges.append((start, day - ONE_DAY))
            start = None
    return [*ranges, (start, last)] if start else ranges


def default_unit(length):
    """Few enough bars to tell them apart."""
    return "day" if length <= 100 else "week" if length <= 400 else "month"
