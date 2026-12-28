"""The past that GitHub still knows: stars, forks, issues and pull requests have dates.

It may take many requests, and it can wait: it is read after the figures of the day, one kind at a time,
and asked again at each collection until it is known.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from . import queries
from .github import Problem, dig

PAST_LIMIT = 50_000  # of a kind in a repository, that is 500 requests out of the 5,000 allowed in an hour
PAGE = 100
WEEKS = 30  # of stars in a page
RESERVE = 1000  # requests left to the other programs
KINDS = {"stars": "stars", "forks": "forks", "issues": "issues", "pulls": "pull requests"}


class Later(Problem):
    pass


def work(store, repository, node, now):
    """What is not known up to yesterday. A number that GitHub did not give is None: it will be read another day."""
    yesterday = (now - timedelta(days=1)).date().isoformat()
    totals = {
        "stars": node.get("stargazerCount"),
        "forks": node.get("forkCount"),
        "issues": dig(node, "everyIssue", "totalCount"),
        "pulls": dig(node, "everyPull", "totalCount"),
    }
    parts = [
        Past(repository, node, kind, total, store.past_missing(repository, kind, yesterday))
        for kind, total in totals.items()
    ]
    return [part for part in parts if part.total is not None and part.since is not None]


@dataclass
class Past:
    """The dates of a kind in a repository, since a day or since ever."""

    repository: int
    node: dict
    kind: str
    total: int
    since: str

    def requests(self, now):
        """About how many are needed."""
        if not self.total:
            return 0
        if self.kind == "stars":
            first = date.fromisoformat(self.since or self.node["createdAt"][:10])
            return min((now.date() - first).days // 7, self.total) // WEEKS + 1
        return 1 if self.since or self.total > PAST_LIMIT else self.total // PAGE + 1

    def read(self, client, store):
        repository, kind, total, since = self.repository, self.kind, self.total, self.since
        if total > PAST_LIMIT and kind != "stars" and not since:
            with store.writing():
                store.refuse_past(repository, kind, total)
            return
        left = client.left.get("graphql")
        if kind != "stars" and left is not None and total / PAGE > left - RESERVE:
            raise Later("It takes many requests. It will be read later, when GitHub allows more of them.")
        today = client.now.date().isoformat()
        if kind == "stars":
            found = {"stars": _stars(client, self.node["nameWithOwner"], since) if total else {}}
        else:
            found = _dates(client, self.node["id"], kind, since) if total else {}
        with store.writing():
            store.save_past(repository, found, kind, today)


def _stars(client, name, since):
    """The stars of each day. GitHub gives them week by week, the last one first."""
    given = {}
    for page in client.pages(f"/repos/{name}/stargazers/history", per_page=WEEKS):
        for week in page:
            start = datetime.fromtimestamp(week["week"], timezone.utc).date()
            for offset, number in enumerate(week["days"]):
                if number:
                    given[(start + timedelta(days=offset)).isoformat()] = number
        if not page or start.isoformat() < since:
            break
    return given


def _dates(client, identifier, kind, since):
    """How many were opened and closed each day, since a day or since ever."""
    opened, closed = Counter(), Counter()
    order = queries.LATEST_FIRST[kind] if since else queries.OLDEST_FIRST
    path = "node", {"pulls": "pullRequests"}.get(kind, kind)
    # One that this account may not see has no date for it: the total tells that it exists
    for item in client.connection(queries.PAST[kind], *path, refused=[], id=identifier, order=order):
        if item.get("updatedAt", item["createdAt"])[:10] < since:
            break
        if item["createdAt"][:10] >= since:
            opened[item["createdAt"][:10]] += 1
        if item.get("closedAt") and item["closedAt"][:10] >= since:
            closed[item["closedAt"][:10]] += 1
    return {kind: opened, f"{kind} closed": closed}
