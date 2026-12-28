"""The past that GitHub still knows: stars, forks, issues and pull requests have dates.

It may take many requests, and it can wait: it is read after the figures of the day, one kind at a time,
and asked again at each collection until it is known.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone

from . import queries
from .github import Problem, dig

PAST_LIMIT = 50_000  # of a kind in a repository, that is 500 requests out of the 5,000 allowed in an hour
PAGE = 100
RESERVE = 1000  # requests left to the other programs
KINDS = {"stars": "stars", "forks": "forks", "issues": "issues", "pulls": "pull requests"}


class Later(Problem):
    pass


def recover(client, store, repository, node, attempt):
    """Reads what is missing. ``attempt(what, action)`` records the failures."""
    totals = {
        "stars": node.get("stargazerCount"),
        "forks": node.get("forkCount"),
        "issues": dig(node, "everyIssue", "totalCount"),
        "pulls": dig(node, "everyPull", "totalCount"),
    }  # one that GitHub did not give is None
    yesterday = (client.now - timedelta(days=1)).date().isoformat()
    for kind, total in totals.items():
        since = store.past_missing(repository, kind, yesterday)
        if total is not None and since is not None:
            attempt(
                f"past of the {KINDS[kind]}",
                lambda kind=kind, total=total, since=since: _read(client, store, repository, node, kind, total, since),
            )


def _read(client, store, repository, node, kind, total, since):
    if total > PAST_LIMIT and kind != "stars" and not since:
        with store.writing():
            store.refuse_past(repository, kind, total)
        return
    left = client.left.get("graphql")
    if kind != "stars" and left is not None and total / PAGE > left - RESERVE:
        raise Later("It takes many requests. It will be read later, when GitHub allows more of them.")
    today = client.now.date().isoformat()
    if kind == "stars":
        found = {"stars": _stars(client, node["nameWithOwner"], since) if total else {}}
    else:
        found = _dates(client, node["id"], kind, since) if total else {}
    with store.writing():
        store.save_past(repository, found, kind, today)


def _stars(client, name, since):
    """The stars of each day. GitHub gives them week by week, the last one first."""
    given = {}
    for page in client.pages(f"/repos/{name}/stargazers/history", per_page=30):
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
