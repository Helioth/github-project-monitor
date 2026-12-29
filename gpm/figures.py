"""What the window shows, computed from the history: figures of a period, chart, health of the collection.

Everything works on a list of repositories: one of them, or all those that are followed.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from . import config, history, words
from .history import ONE_DAY
from .queries import CAN_PUSH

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
    short: str = ""  # for the narrow places, if the name is long


METRICS = {
    metric.key: metric
    for metric in (
        Metric("views", "Views", FLOW, "Pages of the repository opened on GitHub."),
        Metric(
            "visitors", "Visitors/day", AVERAGE,
            "Different visitors of one day, on average. Someone who comes back the next day counts again,"
            " so these numbers are never added.",
            "Visitors",
        ),
        Metric("clones", "Clones", FLOW, "Most clones are made by machines: automatic tests, mirrors, search engines."),
        Metric("cloners", "Cloners/day", AVERAGE,
               "Different computers that cloned the repository in one day, on average. Most are machines.", "Cloners"),
        Metric("downloads", "Downloads", STOCK, "Downloads of the files of the releases, deleted files included."),
        Metric("stars", "Stars", STOCK, "GitHub does not date the stars that were taken back: in the past recovered"
               " at the first collection, they are missing."),
        Metric("forks", "Forks", STOCK, "Copies of the repository on GitHub."),
        Metric("watchers", "Watchers", STOCK, "People who receive every notification of the repository."),
        Metric("issues", "Open issues", STOCK, "Issues that are not closed.", "Issues"),
        Metric("pulls", "Open pull requests", STOCK, "Pull requests that are neither merged nor closed.", "Pull req."),
    )
}  # fmt: skip
TOTALS = [key for key, metric in METRICS.items() if metric.kind == STOCK]
OLDEST = date(2008, 1, 1)  # GitHub opened: for a repository whose creation is not known yet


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
    too_many: set = field(default_factory=set)  # metrics whose past is too long to be read
    heard: bool = True  # its issues and pull requests were read once, unless others maintain it: they never are then

    @property
    def short(self):
        return self.name.split("/")[-1]

    @property
    def read_on(self):
        """The last day on which GitHub told its totals."""
        return max(self.series["stars"], default=OLDEST)

    @property
    def maintained(self):
        """By you: its traffic, its issues and its pull requests are read. It is supposed so until this is known."""
        return self.row["permission"] in (*CAN_PUSH, None)

    @property
    def refused(self):
        """Its traffic is refused to who maintains it. For the others, this is normal."""
        return bool(self.row["no_traffic"]) and self.row["permission"] in CAN_PUSH and not self.row["gone"]

    @property
    def not_in_plan(self):
        """Refused for as long as the plan does not change: a sum does not wait for it."""
        return self.refused and words.NOT_IN_PLAN in self.row["no_traffic"]

    @property
    def absent(self):
        """GitHub gives the same answer for what was deleted and for what a sign-in may not see."""
        gone, hidden = self.row["gone"], ", or hidden from your sign-in" * bool(self.row["private"])
        return f"not found on GitHub since {gone}: deleted{hidden}" if gone else ""


def load(store, settings):
    """The followed repositories, with their whole history."""
    login = store.login()
    return [read(store, row) for row in store.repositories() if config.is_followed(row, settings, login)]


def read(store, row):
    """The whole history of a repository."""
    traffic = store.rows("SELECT * FROM traffic WHERE repository = ?", row["id"])
    created = date.fromisoformat(row["created"]) if row["created"] else OLDEST
    born = min([created, *(date.fromisoformat(line["day"]) for line in traffic)])
    repository = Repository(row["id"], row["name"], dict(row), born)
    _load_traffic(repository, traffic)
    _load_totals(repository, store)
    repository.releases = [
        (date.fromisoformat(line["day"]), line["name"])
        for line in store.rows("SELECT day, name FROM releases WHERE repository = ? ORDER BY day", row["id"])
    ]
    last = store.rows("SELECT visitors, cloners FROM windows WHERE repository = ? ORDER BY day DESC LIMIT 1", row["id"])
    repository.different = tuple(last[0]) if last else None
    if repository.maintained:
        repository.heard = all(store.cursor(row["id"], source) for source in ("issue", "pull"))
    return repository


def _load_traffic(repository, traffic):
    days = [date.fromisoformat(line["day"]) for line in traffic]
    for kind, people in (("views", "visitors"), ("clones", "cloners")):
        known = [
            (day, line[kind], line[people], line[f"{kind}_read"])
            for day, line in zip(days, traffic)
            if line[kind] is not None and line[f"{kind}_read"]
        ]
        finals = {moment: history.last_final_day(moment) for moment in {moment for *_, moment in known}}
        repository.series[kind] = {day: number for day, number, _, _ in known}
        repository.series[people] = {day: number for day, _, number, _ in known if number is not None}
        provisional = {day for day, _, _, moment in known if day > finals[moment]}
        repository.provisional[kind] = repository.provisional[people] = provisional


def _load_totals(repository, store):
    past = {}
    for line in store.rows("SELECT kind, day, number FROM past WHERE repository = ?", repository.id):
        past.setdefault(line["kind"], {})[date.fromisoformat(line["day"])] = line["number"]
    dated = {}
    for line in store.rows("SELECT * FROM recovered WHERE repository = ?", repository.id):
        key = line["kind"]
        if line["until"]:
            until = date.fromisoformat(line["until"])
            gained, lost = past.get(key, {}), past.get(f"{key} closed", {})
            dated[key] = history.dated_total(gained, lost, repository.born, until), lost
        elif line["too_many"]:
            repository.too_many.add(key)
    counts = store.rows("SELECT * FROM counts WHERE repository = ?", repository.id)
    days = [date.fromisoformat(line["day"]) for line in counts]
    for key in TOTALS:
        counted = {day: line[key] for day, line in zip(days, counts) if line[key] is not None}
        repository.series[key] = history.stock(counted, *dated.get(key, ()))
        repository.provisional[key] = set()


# ---------------------------------------------------------------------------- figures of a period


@dataclass(frozen=True)
class Figure:
    number: "float | None"  # to sort
    value: str
    change: str = ""
    gained: "int | None" = None  # for a total: the difference since the beginning of the period
    note: str = ""  # what must be known to read the figure
    help: str = ""
    partial: bool = False  # the number itself lacks days or repositories, and not only what it is compared with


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


@dataclass(frozen=True)
class _Known:
    """What is known of a metric in a period, for several repositories or for one."""

    repositories: list  # those of which something is known
    first: date  # since when
    note: str  # what is missing in the sum, in a few words; empty if nothing is
    sentences: list
    missing: bool = False  # nothing, or nothing recent, is known of a repository


def _known(repositories, metric, first, today):
    """A repository that is not known in the whole period is said, since the sum is then not that of all."""
    key, stock = metric.key, metric.kind == STOCK
    # The traffic of the repositories of other people will never be known: they are not waited for
    asked = [
        r
        for r in repositories
        if stock or r.series[key] or not r.row["no_traffic"] or (r.refused and not r.not_in_plan)
    ]
    known = [r for r in asked if r.series[key]]
    if not known:
        return _Known([], first, "", [])
    spans = {r.id: (min(r.series[key]), max(r.series[key])) for r in known}
    since = max(first, min(start for start, _ in spans.values()))
    recent = today - 2 * ONE_DAY
    late = [(spans[r.id][0], r.short) for r in known if spans[r.id][0] > max(since, r.born) + ONE_DAY]
    ended = [(spans[r.id][1], r.short) for r in known if spans[r.id][1] < recent]
    ended = ended if stock and len(ended) < len(known) else []
    never = [r.short for r in asked if not r.series[key]]
    note = ""
    if late:
        note = f"{len(known) - len(late)} of {len(asked)} repositories before {_day(max(late)[0], today)}"
    elif ended:
        note = f"{len(known) - len(ended)} of {len(asked)} repositories since {_day(min(ended)[0], today)}"
    elif never:
        note = f"{len(known)} of {len(asked)} repositories"
    before = "its first known total is used" if stock else "nothing is known of it"
    sentences = [f"Nothing is known yet of {words.names(never)}."] if never else []
    sentences += [
        f"{name} is known since {_day(day, today)}: before, {before}." for day, name in sorted(late)[-words.MOST :]
    ]
    sentences += [
        f"The last known total of {name} is that of {_day(day, today)}." for day, name in sorted(ended)[: words.MOST]
    ]
    refused = [] if stock else [r for r in asked if r.refused]
    if refused:
        names = words.names([r.short for r in refused])
        sentences.append(f"The traffic of {names} is refused now. {refused[0].row['no_traffic']}")
    return _Known(known, since, note, sentences, bool(never or ended))


def _day(day, today):
    return words.day(day, year=day.year != today.year)


def _nothing(repositories, metric):
    """The figure of what is not known."""
    if metric.kind != STOCK and all(r.row["no_traffic"] for r in repositories):
        text = f"{metric.help}\n{_why_empty(repositories, metric)}"
        note = "not in this plan" if any(r.not_in_plan for r in repositories) else "maintainers only"
        note = "refused" if any(r.refused and not r.not_in_plan for r in repositories) else note
        return Figure(None, words.UNKNOWN, note=note, help=text)
    return Figure(None, words.UNKNOWN, note="no data yet", help=metric.help)


def _flow_figure(repositories, metric, period, first, today):
    found = _known(repositories, metric, first, today)
    present = [(r, history.total(r.series[metric.key], first, today)) for r in found.repositories]
    present = [(r, total) for r, total in present if total.known]
    if not present:
        return _nothing(repositories, metric)
    averaged = metric.kind == AVERAGE
    value = sum(total.value / total.known if averaged else total.value for _, total in present)
    help_lines, note = [metric.help, *found.sentences], found.note
    expected = history.days(max(first, min(r.born for r in found.repositories)), today)
    days = _complete_days(found.repositories, metric.key, expected)
    if days < history.ENOUGH * min(len(expected), max(1, len(expected) - 2)):  # GitHub is up to two days late
        note = note or f"{days} of {len(expected)} days"
        help_lines.append(f"Complete days: {days} of {len(expected)}.")
    change = ""
    if period != "all":
        change, sentences = _evolution([r for r, _ in present], metric, int(period), today)
        help_lines += sentences
    different = repositories[0].different if len(repositories) == 1 else None
    if averaged and different and different[metric.key == "cloners"] is not None:
        number = words.number(different[metric.key == "cloners"])
        help_lines.append(f"GitHub counted {number} different {metric.key} in 14 days.")
    return Figure(value, words.number(value), change, note=note, help="\n".join(help_lines), partial=bool(note))


def _complete_days(repositories, key, days):
    """How many days are known for all the repositories that were already followed."""
    starts = [(r.series[key], min(r.series[key])) for r in repositories]
    present = [[series for series, start in starts if start <= day] for day in days]
    return sum(bool(several) and all(day in series for series in several) for day, several in zip(days, present))


def _evolution(repositories, metric, length, today):
    """The comparison of a sum with the period before, and the sentences that explain it.

    It is that of the same repositories, or there is none: a percentage of others would be read as that of the sum.
    """
    key = metric.key
    last = max((day for r in repositories for day in r.series[key] if day not in r.provisional[key]), default=OLDEST)
    start = last - (length - 1) * ONE_DAY
    if last < today - FRESH * ONE_DAY or min(r.born for r in repositories) >= start:
        return "", ["Not enough data yet to compare with the period before."]
    several = [history.compare(r.series[key], r.provisional[key], length, last, r.born) for r in repositories]
    unknown = [r.short for r, comparison in zip(repositories, several) if not comparison]
    if unknown:
        return "", [f"Not compared with the {length} days before: not enough is known of {words.names(unknown)}."]
    now, before = map(sum, zip(*several))
    share = length if metric.kind == AVERAGE else 1  # a sum of different people means nothing
    sentences = [
        f"{words.number(now / share)} from {words.span(start, last)}, "
        f"{words.number(before / share)} in the {length} days before."
    ]
    new = [r.short for r in repositories if r.born > start - length * ONE_DAY]
    if new:
        their = "its" if len(new) == 1 else "their"
        sentences.append(f"Nothing is counted for {words.names(new)} before {their} creation.")
    return words.evolution(now, before, share), sentences


def _stock_figure(repositories, metric, period, first, today):
    key, found = metric.key, _known(repositories, metric, first, today)
    if not found.repositories:
        return _nothing(repositories, metric)
    value = sum(r.series[key][max(r.series[key])] for r in found.repositories)
    partial = found.missing
    changes = [history.change(r.series[key], r.born, first, today) for r in found.repositories]
    changes = [change for change in changes if change is not None]
    gained = sum(changes) if changes and period != "all" else None
    note, sentences = found.note, list(found.sentences)
    last = max(max(r.series[key]) for r in found.repositories)
    if last < today - 2 * ONE_DAY:
        note, partial = f"on {_day(last, today)}", True
        sentences.append("Nothing more recent is known.")
    elif found.first > max(first, min(r.born for r in found.repositories)) + ONE_DAY:
        note = note or f"since {_day(found.first, today)}"
        sentences.append("Nothing is known before.")
    too_many = [r.short for r in found.repositories if key in r.too_many]
    if too_many:
        note = note and f"{note}, the past is too long to be read"
        sentences.append(f"{words.names(too_many)}: there are too many of them to read those of the past.")
    text = "\n".join([metric.help, *sentences])
    return Figure(value, words.number(value), words.signed(gained), gained, note, text, partial)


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
    known: dict = field(default_factory=dict)  # {day of the line: how many repositories are known}
    repositories: int = 1  # how many of them are added
    names: list = field(default_factory=list)  # theirs, if several are looked at
    parts: dict = field(default_factory=dict)  # {first day: what each one counts for, as (value, whether it is known)}
    empty: str = ""  # what to say instead of drawing

    @property
    def partial(self):
        """The days of the line where a repository is not known."""
        return {day for day, known in self.known.items() if known < self.repositories}

    def detail(self, day):
        """What makes the number of a day or of a bar, largest first: (repository, value, whether it is known)."""
        found = [(name, *part) for name, part in zip(self.names, self.parts.get(day, ())) if part[0]]
        return sorted(found, key=lambda one: -abs(one[1]))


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
    several = len(repositories) > 1
    titles = words.titles([r.name for r in repositories])
    marks = [
        (day, f"{titles[r.name]}: {name}" if several else name)
        for r in repositories for day, name in r.releases if first <= day <= today
    ]  # fmt: skip
    common = {"first": first, "last": today, "marks": sorted(marks), "averaged": metric.kind == AVERAGE}
    common["repositories"], common["names"] = len(known), [titles[r.name] for r in known if several]
    days = set().union(*(r.series[key] for r in known))
    common["gaps"] = _gaps(days, max(first, born), today)
    if unit == "total":
        three = history.added([(r.series[key], r.born) for r in known])
        line, counted, parts = ({day: n for day, n in found.items() if first <= day <= today} for found in three)
        return Drawing(metric.name, line=line, known=counted, parts=parts, unit="day", **common)
    if metric.kind == STOCK:
        buckets = [history.gain_buckets(r.series[key], r.born, first, today, unit) for r in known]
        title = f"New {metric.name.lower()}"
    else:
        averaged = metric.kind == AVERAGE
        buckets = [
            history.flow_buckets(r.series[key], r.provisional[key], r.born, first, today, unit, averaged) for r in known
        ]
        title = metric.name
    parts = {bars[0].first: [(bar.value, True) for bar in bars] for bars in zip(*buckets)}
    return Drawing(title, bars=history.summed(buckets), parts=parts, unit=unit, **common)


def _gaps(days, first, today):
    """The days without data. GitHub is up to two days late: these are not missing yet."""
    gaps = history.unknown_ranges(days, first, today)
    if gaps and gaps[-1][1] == today and gaps[-1][0] >= today - 2 * ONE_DAY:
        gaps.pop()
    return gaps


def _why_empty(repositories, metric):
    first = sorted(repositories, key=lambda r: (not r.refused, r.not_in_plan))  # what can be changed
    reasons = [r.row["no_traffic"] for r in first if r.row["no_traffic"]]
    if metric.kind != STOCK and reasons:
        return reasons[0]
    return "Nothing is known yet. The first figures come as soon as a collection has read them."


def spark(repositories, key, period, today, points=16):
    """A small curve for the list: about ``points`` Buckets, with averages by day.

    Averages, since the last days are not known yet: with sums, each curve would end with a fall.
    """
    first = start_of(period, repositories, key, today)
    parts, partial = [(r.series[key], r.born) for r in repositories if r.series[key]], set()
    if parts and METRICS[key].kind == STOCK:
        total, known, _ = history.added(parts)
        partial = {day for day, number in known.items() if number < len(parts)}
        parts = [(total, min(total))]
    size, result = max(1, ((today - first).days + points) // points), []
    while first <= today:
        last = min(today, first + (size - 1) * ONE_DAY)
        totals = [(history.total(series, first, last), born) for series, born in parts]
        found = [total.value / total.known for total, _ in totals if total.known]
        complete = all(total.known or last < born for total, born in totals)
        complete = complete and partial.isdisjoint(history.days(first, last))
        result.append(history.Bucket(first, last, sum(found) if found else None, complete))
        first = last + ONE_DAY
    return result


# ---------------------------------------------------------------------------- health of the collection


def never_complete(repositories):
    """What is said while no collection has read a repository to its end."""
    return "Not complete yet" if any(r.series["stars"] for r in repositories) else "Nothing collected yet"


def health(repositories, today):
    """Since when the traffic is collected, and which days are lost, in one or two sentences."""
    known = [r for r in repositories if r.series["views"] and not r.row["gone"]]
    if not known:
        return "No day of traffic is known yet."
    starts = [min(r.series["views"]) for r in known]
    missing = {
        day
        for r, start in zip(known, starts)
        for first, last in _gaps(r.series["views"], start, today)
        for day in history.days(first, last)
    }
    since = f"since {words.day(min(starts))}"
    if max(starts) > min(starts) + ONE_DAY:
        since += f", and for all the repositories since {words.day(max(starts))}"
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
