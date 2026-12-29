"""Calculations on the history. Nothing here reads a file, the network or the clock.

A series is a dictionary {day: number}. A day that is not in it is unknown, which is not zero.
Days are those of GitHub, in UTC.
"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta

ONE_DAY = timedelta(days=1)
ENOUGH = 0.9  # share of the days that must be known to compare two periods
UNITS = "day", "week", "month", "year"


def days(first, last):
    """Every day from the first to the last, both included."""
    return list(map(date.fromordinal, range(first.toordinal(), last.toordinal() + 1)))


def last_final_day(read_at):
    """GitHub still corrects a day for a while: it is final once read a full day after its end."""
    return datetime.fromisoformat(read_at[:19]).date() - 2 * ONE_DAY


# ---------------------------------------------------------------------------- series


def dated_total(gained, lost, born, until):
    """A running total rebuilt from dated events. What is dated before the creation counts from the first day."""
    changes = {}
    for events, sign in ((gained, 1), (lost, -1)):
        for day, number in events.items():
            changes[max(day, born)] = changes.get(max(day, born), 0) + sign * number
    series, total = {}, 0
    for day in days(born, until):
        total += changes.get(day, 0)
        series[day] = total
    return series


def stock(counted, dated=None, lost=None):
    """A running total, day after day: what was counted on some days, and between them the dated events.

    ``dated`` is the total of the events alone, and ``lost`` how many of them made it smaller, by day.

    GitHub does not date everything: forks of forks, stars of deleted accounts. What the events do not
    explain is added to the days before the first count, so that it never looks like a sudden gain.
    """
    if not dated or not counted:
        return dict(counted or dated or {})
    undated = _undated(counted, dated, lost or {}, min(counted), 0)
    series = {}
    for day in days(min([*counted, *dated]), max([*counted, *dated])):
        if day in counted:
            series[day] = counted[day]
            undated = _undated(counted, dated, lost or {}, day, undated)
        elif day in dated:
            series[day] = max(0, dated[day] + undated)
    return series


def _undated(counted, dated, lost, day, known):
    """What a count holds beyond the dated events, as near as possible to what was known of it.

    The hour of the count is not known: each event of its day came before or after it.
    """
    if day not in dated:
        return known
    fewest = dated.get(day - ONE_DAY, 0) - lost.get(day, 0)
    most = dated[day] + lost.get(day, 0)
    return min(max(known, counted[day] - most), counted[day] - fewest)


def added(several):
    """The sum of several running totals, given as (series, day of the creation).

    One that is not known on a day counts for its last value, or before all of them for the first one:
    a repository that begins to be followed is not a gain.
    Returns (sums, {day: how many are known}, {day: what each one counts for, as (value, whether it is known)}).
    """
    every = sorted(set().union(*(series for series, _ in several)))
    sums, known, columns = dict.fromkeys(every, 0), dict.fromkeys(every, 0), []
    for series, born in several:
        first, column = min(series), []
        new = first <= born + ONE_DAY
        value = 0 if new else series[first]
        for day in every:
            value, read = series.get(day, value), day in series or (new and day < first)
            sums[day] += value
            known[day] += read
            column.append((value, read))
        columns.append(column)
    return sums, known, dict(zip(every, zip(*columns)))


# ---------------------------------------------------------------------------- figures of a period


@dataclass(frozen=True)
class Total:
    value: int  # sum of the known days
    known: int  # number of known days
    days: int  # number of days of the period


def total(series, first, last):
    found = [series[day] for day in days(first, last) if day in series]
    return Total(sum(found), len(found), (last - first).days + 1)


def change(series, born, first, last):
    """How much a running total moved in a period, or since its first known day in this period."""
    known = sorted(day for day in series if day >= first - ONE_DAY)
    return _gain(series, known, born, first, last)[0]


def _gain(series, known, born, first, last):
    """What a total gained in some days, from the last one of the ``known`` days before them.

    Returns (number or None, whether nothing is missing). A first total is a gain if it is that of the creation.
    """
    position = bisect_left(known, first)
    inside = known[position : bisect_right(known, last)]
    if not inside:
        return None, last < born
    if position:
        before = known[position - 1]
        return series[inside[-1]] - series[before], inside[-1] == last and before == first - ONE_DAY
    if inside[0] <= born + ONE_DAY:
        return series[inside[-1]], inside[-1] == last
    return (series[inside[-1]] - series[inside[0]] if len(inside) > 1 else None), False


def compare(series, provisional, length, last, born):
    """The sums of the ``length`` days up to ``last`` and of as many before, or None if too many are unknown.

    Provisional days are unknown here. The days before the creation count as zeros.
    """
    totals = []
    for end in (last, last - length * ONE_DAY):
        period = days(end - (length - 1) * ONE_DAY, end)
        found = [series[day] for day in period if day in series and day not in provisional]
        known = len(found) + sum(day < born for day in period)
        if known < ENOUGH * length:
            return None
        totals.append(sum(found))
    return tuple(totals)


# ---------------------------------------------------------------------------- what the chart draws


@dataclass(frozen=True)
class Bucket:
    """A day, a week, a month or a year of the chart."""

    first: date
    last: date
    value: "float | None"  # None is unknown
    complete: bool  # it is over, and every day is known and final
    known: int = 1  # repositories of which something is known, or that did not exist yet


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
    """The days, weeks, months or years of a period that ends today, cut at its ends.

    As (first day, last day, whole): one that began before the period is not whole, nor is that of today.
    """
    found, start = [], start_of(first, unit)
    while start <= last:
        following = next_start(start, unit)
        whole = start >= first and following <= last
        found.append((max(start, first), min(following - ONE_DAY, last), whole))
        start = following
    return found


def flow_buckets(series, provisional, born, first, last, unit, averaged=False):
    """Sums, or averages per day for what cannot be summed, such as unique visitors."""
    result = []
    for start, end, whole in intervals(first, last, unit):
        expected = days(max(start, born), end)  # nothing can be missing before the creation
        found = [series[day] for day in expected if day in series]
        value = None
        if found:
            value = sum(found) / len(found) if averaged else sum(found)
        final = len(found) == len(expected) and not any(day in provisional for day in expected)
        result.append(Bucket(start, end, value, whole and final, int(value is not None or end < born)))
    return result


def gain_buckets(series, born, first, last, unit):
    """What a running total gained in each interval. Their sum is the change of the period."""
    known, result = sorted(day for day in series if day >= first - ONE_DAY), []
    for start, end, whole in intervals(first, last, unit):
        value, complete = _gain(series, known, born, start, end)
        result.append(Bucket(start, end, value, whole and complete, int(value is not None or end < born)))
    return result


def summed(several):
    """The buckets of several repositories, added one by one."""
    result = []
    for group in zip(*several):
        values = [bucket.value for bucket in group if bucket.value is not None]
        complete = all(bucket.complete for bucket in group)
        known = sum(bucket.known for bucket in group)
        result.append(Bucket(group[0].first, group[0].last, sum(values) if values else None, complete, known))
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
