"""Numbers, dates and durations as they are written in the window: always in English."""

from datetime import datetime, timezone
from pathlib import Path

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
UNKNOWN = "–"
MOST = 4  # names in a sentence
NOT_IN_PLAN = "The plan of its owner on GitHub does not include it"


def number(value):
    """1,234 or, for an average, 6.1."""
    if value is None:
        return UNKNOWN
    if value < 100 and round(value, 1) != round(value):
        return f"{value:.1f}"
    return f"{round(value):,}"


def short(value):
    """12.3k rather than 12,345, for the narrow places: from 10,000 on, three digits are enough."""
    if value is None or value < 10_000:
        return number(value)
    size, letter = next(one for one in ((1e9, "B"), (1e6, "M"), (1e3, "k")) if value >= 0.9995 * one[0])
    return f"{value / size:.3g}{letter}"


def signed(value, write=number):
    """+3, −3, or nothing for 0."""
    return "" if not value else f"{'+' if value > 0 else '−'}{write(abs(value))}"


def evolution(now, before, share=1):
    """+18%, ×24 when it is much more, or the difference when the sum before is too small for a percentage.

    ``share`` makes averages of the sums. It is short, since it is written under a figure.
    """
    if before < 10:
        return signed((now - before) / share, short)
    percent = round(100 * (now - before) / before)
    return f"×{short(now / before)}" if percent >= 1000 else f"{signed(percent)}%" if percent else "stable"


def plural(count, singular, several=""):
    return f"{number(count)} {singular if count == 1 else several or f'{singular}s'}"


def path(place):
    """~/code/tool rather than /home/name/code/tool."""
    try:
        return str(Path("~", Path(place).relative_to(Path.home())))
    except ValueError:
        return str(place)


def titles(repositories):
    """{owner/name: what a list shows of it}. Without its owner, if it is the same one for all of them."""
    owners = {name.split("/")[0] for name in repositories}
    return {name: name if len(owners) > 1 else name.split("/")[-1] for name in repositories}


def names(several):
    return ", ".join(several[:MOST]) + (f" and {len(several) - MOST} more" if len(several) > MOST else "")


def failures(rows):
    """What could not be read, as (name, what, reason): one line for all those that have the same reason."""
    found = {}
    for name, what, reason in rows:
        found.setdefault((what, reason), []).append(name)
    return [f"{names(several)}, {what}: {reason}" for (what, reason), several in found.items()]


def day(date, year=True):
    return f"{date.day} {MONTHS[date.month - 1]}{f' {date.year}' if year else ''}"


def span(first, last):
    """A period: 3 Jun 2026, or 28 May to 3 Jun 2026."""
    if first == last:
        return day(first)
    return f"{day(first, year=first.year != last.year)} to {day(last)}"


def reason(error):
    """What went wrong, without the number and the quotes that Python adds for a file."""
    if isinstance(error, OSError) and error.strerror:
        return ": ".join(filter(None, [error.strerror, str(error.filename or "")]))
    return str(error)


def moment(text):
    """The date and time, in local time, of what was written in UTC."""
    local = parse(text).astimezone()
    return f"{day(local)}, {local:%H:%M}"


def parse(text):
    return datetime.fromisoformat(text[:19]).replace(tzinfo=timezone.utc)


def ago(text, now=None):
    """2 h ago, 3 days ago."""
    seconds = ((now or datetime.now(timezone.utc)) - parse(text)).total_seconds()
    if seconds < 60:
        return "just now"
    for size, name in ((86400 * 365, "year"), (86400 * 60, "month"), (86400, "day"), (3600, "h"), (60, "min")):
        if seconds >= size:
            count = int(seconds // (86400 * 30 if name == "month" else size))
            return f"{count} {name} ago" if name in ("h", "min") else f"{plural(count, name)} ago"
    return ""
