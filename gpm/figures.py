"""What the window shows, computed from the history: figures of a period, chart, health of the collection.

Everything works on a list of repositories: one of them, or all those that are followed.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from . import config, history, words
from .history import ONE_DAY

FLOW, AVERAGE, STOCK = "flow", "average", "stock"
PERIODS = {"7": "7 days", "30": "30 days", "90": "90 days", "365": "1 year", "all": "All"}
UNITS = {"day": "By day", "week": "By week", "month": "By month", "year": "By year"}
GAIN_UNITS = {
    "total": "Total",
    "day": "New by day",
    "week": "New by week",
    "month": "New by month",
    "year": "New by year",
}
SHORTEST = 14  # days of the chart of a repository that has just been created
FRESH = 5  # days: older figures say nothing about the present
MEMORY_OF_GITHUB = 14  # days of traffic
WARNING = 10  # days without collection


@dataclass(frozen=True)
class Metric:
    key: str
    name: str
    kind: str
    help: str


METRICS = {
    metric.key: metric
    for metric in (
        Metric("views", "Views", FLOW, "Pages of the repository opened on GitHub."),
        Metric(
            "visitors", "Visitors/day", AVERAGE,
            "Different visitors of one day, on average. Someone who comes back the next day counts again,"
            " so these numbers are never added.",
        ),
        Metric("downloads", "Downloads", STOCK, "Downloads of the files of the releases, deleted files included."),
        Metric("stars", "Stars", STOCK, "GitHub does not date the stars that were taken back: in the past recovered"
               " at the first collection, they are missing."),
        Metric("clones", "Clones", FLOW, "Most clones are made by machines: automatic tests, mirrors, search engines."),
        Metric("cloners", "Cloners/day", AVERAGE,
               "Different computers that cloned the repository in one day, on average. Most are machines."),
        Metric("forks", "Forks", STOCK, "Copies of the repository on GitHub."),
        Metric("issues", "Open issues", STOCK, "Issues that are not closed."),
        Metric("pulls", "Open pull requests", STOCK, "Pull requests that are neither merged nor closed."),
        Metric("watchers", "Watchers", STOCK, "People who receive every notification of the repository."),
    )
}  # fmt: skip
MAIN = "views", "visitors", "downloads", "stars"


# ---------------------------------------------------------------------------- what is loaded


@dataclass
class Repository:
    id: int
    name: str
    row: dict
    born: date
    series: dict = field(default_factory=dict)  # {metric: {day: number}}
    provisional: dict = field(default_factory=dict)  # {metric: days that GitHub may still correct}
    releases: list = field(default_factory=list)  # (day, name)
    different: tuple = None  # (visitors, cloners) of the last 14 days

    @property
    def short(self):
        return self.name.split("/")[-1]


def load(store, settings):
    """The followed repositories, with their whole history."""
    login = store.login()
    return [_load(store, row) for row in store.repositories() if config.is_followed(row, settings, login)]


def _load(store, row):
    traffic = store.rows("SELECT * FROM traffic WHERE repository = ?", row["id"])
    counts = store.rows("SELECT * FROM counts WHERE repository = ?", row["id"])
    days = [line["day"] for line in (*traffic, *counts)]
    born = date.fromisoformat(row["created"] or min(days, default=date.today().isoformat()))
    repository = Repository(row["id"], row["name"], dict(row), born)
    for kind, people in (("views", "visitors"), ("clones", "cloners")):
        read = {
            date.fromisoformat(line["day"]): line for line in traffic if line[kind] is not None and line[f"{kind}_read"]
        }
        finals = {moment: history.last_final_day(moment) for moment in {line[f"{kind}_read"] for line in read.values()}}
        repository.series[kind] = {day: line[kind] for day, line in read.items()}
        repository.series[people] = {day: line[people] for day, line in read.items() if line[people] is not None}
        provisional = {day for day, line in read.items() if day > finals[line[f"{kind}_read"]]}
        repository.provisional[kind] = repository.provisional[people] = provisional
    past = {}
    for line in store.rows("SELECT kind, day, number FROM past WHERE repository = ?", row["id"]):
        past.setdefault(line["kind"], {})[date.fromisoformat(line["day"])] = line["number"]
    until = date.fromisoformat(row["past_until"]) if row["past_until"] else None
    for key in ("stars", "watchers", "forks", "issues", "pulls", "downloads"):
        counted = {date.fromisoformat(line["day"]): line[key] for line in counts if line[key] is not None}
        recovered = until if key in past else None
        repository.series[key] = history.stock(counted, past.get(key), past.get(f"{key} closed"), born, recovered)
        repository.provisional[key] = set()
    repository.releases = [
        (date.fromisoformat(line["day"]), line["name"])
        for line in store.rows("SELECT day, name FROM releases WHERE repository = ? ORDER BY day", row["id"])
    ]
    last = store.rows("SELECT visitors, cloners FROM windows WHERE repository = ? ORDER BY day DESC LIMIT 1", row["id"])
    repository.different = tuple(last[0]) if last else None
    return repository


# ---------------------------------------------------------------------------- figures of a period


@dataclass(frozen=True)
class Figure:
    number: "float | None"  # to sort
    value: str
    change: str = ""
    gained: "int | None" = None  # for a total: the difference since the beginning of the period
    note: str = ""  # what must be known to read the figure
    help: str = ""


def start_of(period, repositories, key, today):
    """The first day of a period: a number of days, or everything that is known."""
    if period != "all":
        return today - (int(period) - 1) * ONE_DAY
    return min((min(r.series[key]) for r in repositories if r.series[key]), default=today)


def figure(repositories, key, period, today):
    metric = METRICS[key]
    first = start_of(period, repositories, key, today)
    calculation = _stock_figure if metric.kind == STOCK else _flow_figure
    return calculation(repositories, metric, period, first, today)


def _flow_figure(repositories, metric, period, first, today):
    totals = [history.total(r.series[metric.key], first, today) for r in repositories]
    known = [total for total in totals if total.known]
    help_lines = [metric.help]
    if not known:
        return Figure(None, words.UNKNOWN, note="no data yet", help="\n".join(help_lines))
    averaged = metric.kind == AVERAGE
    value = sum(t.value / t.known for t in known) if averaged else sum(t.value for t in known)
    note = ""
    days = {day for r in repositories for day in r.series[metric.key] if day >= first}
    expected = (today - max(first, min(r.born for r in repositories))).days + 1
    if len(days) < history.ENOUGH * min(expected, max(1, expected - 2)):  # GitHub is up to two days late
        note = f"{len(days)} of {expected} days"
        help_lines.append(f"Only {len(days)} of these {expected} days are known.")
    change = ""
    if period != "all":
        comparison = _compare(repositories, metric.key, int(period), today)
        if comparison:
            result, compared = comparison
            share = int(period) if averaged else 1  # a sum of different people means nothing
            change = words.evolution(result.now, result.before, share)
            start = result.last - (int(period) - 1) * ONE_DAY
            help_lines.append(
                f"{words.number(result.now / share)} from {words.span(start, result.last)}, "
                f"{words.number(result.before / share)} in the {period} days before."
            )
            if compared < len(repositories):
                help_lines.append(f"Compared for the {compared} of {len(repositories)} repositories known long enough.")
        else:
            help_lines.append("Not enough data yet to compare with the period before.")
    different = repositories[0].different if len(repositories) == 1 else None
    if averaged and different and different[metric.key == "cloners"] is not None:
        people = metric.key
        help_lines.append(
            f"GitHub counted {words.number(different[metric.key == 'cloners'])} different {people} in 14 days."
        )
    return Figure(value, words.number(value), change, note=note, help="\n".join(help_lines))


def _compare(repositories, key, length, today):
    """The sums of the repositories that are known in both periods, and their number."""
    oldest = min(r.born for r in repositories)
    several = len(repositories) > 1
    finals = [max((d for d in r.series[key] if d not in r.provisional[key]), default=None) for r in repositories]
    last = max(filter(None, finals), default=None)
    if last is None or last < today - FRESH * ONE_DAY or oldest > last - length * ONE_DAY:
        return None
    found = [
        history.compare(r.series[key], r.provisional[key], length, last, r.born if several else None)
        for r in repositories
    ]
    found = [comparison for comparison in found if comparison]
    if not found:
        return None
    return history.Comparison(sum(c.now for c in found), sum(c.before for c in found), last), len(found)


def _stock_figure(repositories, metric, period, first, today):
    known = [r.series[metric.key] for r in repositories if r.series[metric.key]]
    if not known:
        return Figure(None, words.UNKNOWN, note="no data yet", help=metric.help)
    value = sum(series[max(series)] for series in known)
    gained = None if period == "all" else sum(history.change(series, first, today) or 0 for series in known)
    note, explained, last = "", "", max(map(max, known))
    since = min((day for series in known for day in series if day >= first), default=None)
    if last < today - 2 * ONE_DAY:
        note, explained = f"on {words.day(last, year=last.year != today.year)}", "Nothing more recent is known."
    elif since and since > max(first, min(r.born for r in repositories)) + ONE_DAY:
        note = f"since {words.day(since, year=since.year != today.year)}"
        explained = "Nothing is known before."
    return Figure(
        value,
        words.number(value),
        words.signed(gained),
        gained,
        note,
        "\n".join(filter(None, [metric.help, explained])),
    )


# ---------------------------------------------------------------------------- chart


@dataclass(frozen=True)
class Drawing:
    """What the chart shows. Bars for what happens each day, a line for a total."""

    title: str
    first: date
    last: date
    bars: list = field(default_factory=list)  # Buckets
    line: dict = field(default_factory=dict)  # {day: total}
    gaps: list = field(default_factory=list)  # (first day, last day) without data
    marks: list = field(default_factory=list)  # (day, release)
    unit: str = "day"
    averaged: bool = False
    empty: str = ""  # what to say instead of drawing


def units_of(key):
    """The ways to draw a metric."""
    return GAIN_UNITS if METRICS[key].kind == STOCK else UNITS


def automatic_unit(key, first, today):
    return "total" if METRICS[key].kind == STOCK else history.default_unit((today - first).days + 1)


def drawing(repositories, key, period, today, unit=None):
    """The chart of a metric. Without a unit, the most readable one is chosen."""
    metric = METRICS[key]
    known = [r for r in repositories if r.series[key]]
    first = start_of(period, repositories, key, today)
    if not known:
        return Drawing(metric.name, first, today, empty=_why_empty(repositories, metric))
    born = min(r.born for r in known)
    first = max(first, min(born, today - (SHORTEST - 1) * ONE_DAY))
    unit = unit if unit in units_of(key) else automatic_unit(key, first, today)
    marks = [
        (day, name if len(repositories) == 1 else f"{r.short}: {name}")
        for r in repositories for day, name in r.releases if first <= day <= today
    ]  # fmt: skip
    common = {"first": first, "last": today, "marks": sorted(marks), "averaged": metric.kind == AVERAGE}
    days = set().union(*(r.series[key] for r in known))
    common["gaps"] = _gaps(days, max(first, born), today)
    if unit == "total":
        line = history.added_stocks([r.series[key] for r in known])
        return Drawing(metric.name, line=line, unit="day", **common)
    if metric.kind == STOCK:
        several = [history.gain_buckets(r.series[key], r.born, first, today, unit) for r in known]
        title = f"New {metric.name.lower()}"
    else:
        averaged = metric.kind == AVERAGE
        several = [
            history.flow_buckets(r.series[key], r.provisional[key], r.born, first, today, unit, averaged) for r in known
        ]
        title = metric.name
    return Drawing(title, bars=history.summed(several), unit=unit, **common)


def _gaps(days, first, today):
    """The days without data. GitHub is up to two days late: these are not missing yet."""
    gaps = history.unknown_ranges(days, first, today)
    if gaps and gaps[-1][1] == today and gaps[-1][0] >= today - 2 * ONE_DAY:
        gaps.pop()
    return gaps


def _why_empty(repositories, metric):
    reasons = {r.row["no_traffic"] for r in repositories if r.row["no_traffic"]}
    if metric.kind != STOCK and reasons:
        return reasons.pop()
    return "Nothing is known yet. The first figures come with the next collection."


def spark(repositories, key, period, today, points=16):
    """A small curve for the list: about ``points`` averages by day, None where nothing is known.

    Averages, since the last days are not known yet: with sums, each curve would end with a fall.
    """
    first = start_of(period, repositories, key, today)
    size = max(1, ((today - first).days + points) // points)
    result = []
    while first <= today:
        last = min(today, first + (size - 1) * ONE_DAY)
        known = [total for r in repositories if (total := history.total(r.series[key], first, last)).known]
        result.append(sum(total.value / total.known for total in known) if known else None)
        first = last + ONE_DAY
    return result


# ---------------------------------------------------------------------------- health of the collection


def health(repositories, today):
    """Since when the traffic is collected, and which days are lost, in one sentence."""
    days = set().union(*(r.series["views"] for r in repositories)) if repositories else set()
    if not days:
        return "No day of traffic is known yet."
    missing = [day for first, last in _gaps(days, min(days), today) for day in history.days(first, last)]
    since = f"since {words.day(min(days))}"
    if not missing:
        return f"The traffic of every day is known {since}."
    months = sorted({(day.year, day.month) for day in missing})
    names = ", ".join(f"{words.MONTHS[month - 1]} {year}" for year, month in months[:4])
    more = " and later" if len(months) > 4 else ""
    return f"The traffic is known {since}, except {words.plural(len(missing), 'day')} in {names}{more}."


def days_left(last_success, today):
    """Days before GitHub forgets figures that were not collected; None if there is no hurry."""
    if not last_success:
        return None
    waited = (today - words.parse(last_success).date()) / timedelta(days=1)
    return max(0, int(MEMORY_OF_GITHUB - waited)) if waited >= WARNING else None
