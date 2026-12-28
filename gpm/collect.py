"""One collection: reads GitHub, then writes the history, one repository after the other.

Only an answer writes data. What could not be read keeps its last known value and is recorded with
its reason; it is asked again at the next collection.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import clones, config, queries, running, signin
from .github import Client, Failed, NotFound, NotPermitted, Problem, Stop, dig, graphql_problem
from .store import open_history, stamp

FIRST_LOOK = timedelta(days=90)  # how far back the issues are read the first time
OVERLAP = timedelta(minutes=10)  # read twice rather than never
BATCH = 10  # repositories in one question
PAST_LIMIT = 5000  # beyond, the past of the issues or of the forks would take too many questions
NO_SIGN_IN = "You are not signed in to GitHub. See Preferences › Repositories, or run “gh auth login”."
NOT_YOURS = "GitHub shows the traffic of a repository to its maintainers only."


@dataclass
class Result:
    collected: int = 0  # repositories
    followed: int = 0
    problem: str = ""  # why the collection stopped before its end
    failures: list = field(default_factory=list)  # (repository, what, reason)
    busy: bool = False  # another collection is running


def collect(settings=None):
    """Reads everything once."""
    with running.collection() as mine:
        if not mine:
            return Result(busy=True)
        running.report(0, 0, "")
        store = open_history()
        try:
            return _collect(store, settings or config.load())
        finally:
            store.close()


def _collect(store, settings):
    started = stamp(datetime.now(timezone.utc))
    sign_in = signin.find()
    if sign_in:
        collection = Collection(store, Client(sign_in.token), settings, running.report)
        collection.run()
        result, login = collection.result, collection.login
    else:
        result, login = Result(problem=NO_SIGN_IN), None
    finished = stamp(datetime.now(timezone.utc))
    store.save_run(started, finished, login, result.followed, result.collected, result.problem or None, result.failures)
    return result


class Collection:
    def __init__(self, store, client, settings, report=lambda *_: None):
        self.store, self.client, self.settings, self.report = store, client, settings, report
        self.result = Result()
        self.login = None

    def run(self):
        """Never raises for GitHub: the reasons are in the result."""
        try:
            self.find_repositories()
            followed = [
                row
                for row in self.store.repositories()
                if row["node_id"] and config.is_followed(row, self.settings, self.login)
            ]
            self.result.followed = len(followed)
            self._read_requests()
            for first in range(0, len(followed), BATCH):
                self._read_batch(followed[first : first + BATCH], first)
        except Problem as reason:
            self.result.problem = str(reason)

    def _today(self):
        return self.client.now.date()

    def _attempt(self, name, what, action):
        """What the action returns, or None after having recorded why it failed."""
        try:
            return action()
        except Stop:
            raise
        except Problem as reason:
            self.result.failures.append((name, what, str(reason)))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            self.result.failures.append((name, what, f"GitHub gave an unexpected answer ({error!r})."))
        return None

    # ------------------------------------------------------------------------ which repositories

    def find_repositories(self):
        """Lists the repositories of your accounts. Returns the names of your organisations."""
        viewer = self.client.graphql(queries.VIEWER)[0].get("viewer")
        if not viewer:
            raise Failed("GitHub did not tell which account is signed in.")
        self.login = viewer["login"]
        organisations = [node["login"] for node in dig(viewer, "organizations", "nodes") or [] if node]
        accounts = self.settings["accounts"]
        for account in (self.login, *organisations):
            if accounts.get(account, account == self.login):
                self._attempt(account, "repositories", lambda account=account: self._list(account))
        for row in self.store.repositories():
            if not row["node_id"]:
                self._attempt(row["name"], "repository", lambda row=row: self._identify(row))
        return organisations

    def _list(self, account):
        path = "repositoryOwner", "repositories"
        nodes = list(self.client.connection(queries.OWNED, *path, login=account))
        with self.store.writing():
            present = {self.store.save_repository(queries.repository_facts(node)) for node in nodes}
            for row in self.store.repositories():
                if (
                    row["node_id"]
                    and row["name"].lower().startswith(f"{account.lower()}/")
                    and row["id"] not in present
                ):
                    self.store.mark_gone(row["id"], self._today().isoformat())

    def _identify(self, row):
        """Finds a repository that is known by its name only, maybe a former one."""
        try:
            node = find_by_name(self.client, row["name"])
        except NotFound:
            with self.store.writing():
                self.store.mark_gone(row["id"], self._today().isoformat())
            return
        with self.store.writing():
            self.store.save_repository(queries.repository_facts(node), asked_as=row["id"])

    # ------------------------------------------------------------------------ what is asked of you

    def _read_requests(self):
        for kind, query in queries.SEARCHES.items():
            self._attempt(
                "GitHub", f"what is asked of you ({kind})", lambda kind=kind, query=query: self._ask(kind, query)
            )

    def _ask(self, kind, query):
        found = list(self.client.connection(queries.SEARCH, "search", query=query))
        items = [
            queries.asked(
                item, self.login, self.store.find(item["repository"]["databaseId"], item["repository"]["nameWithOwner"])
            )
            for item in found
        ]
        with self.store.writing():
            self.store.replace_attention(kind, items)

    # ------------------------------------------------------------------------ one repository

    def _read_batch(self, rows, position):
        self.report(position, self.result.followed, rows[0]["name"].split("/")[-1])
        try:
            data, errors = self.client.graphql(queries.DETAILS, ids=[row["node_id"] for row in rows])
            nodes = data["nodes"]
        except Stop:
            raise
        except NotFound:  # none of them exists any more
            nodes, errors = [None] * len(rows), [{"type": "NOT_FOUND", "path": ["nodes", n]} for n in range(len(rows))]
        except Problem as reason:
            self.result.failures += [(row["name"], "everything", str(reason)) for row in rows]
            return
        for index, (row, node) in enumerate(zip(rows, nodes)):
            self.report(position + index, self.result.followed, row["name"].split("/")[-1])
            own = [error for error in errors if (error.get("path") or [])[:2] == ["nodes", index]]
            if node:
                self._attempt(row["name"], "everything", lambda row=row, node=node, own=own: self._read(row, node, own))
            elif any(error.get("type") == "NOT_FOUND" for error in own):
                with self.store.writing():
                    self.store.mark_gone(row["id"], self._today().isoformat())
            else:
                self.result.failures.append((row["name"], "everything", str(graphql_problem(own))))

    def _read(self, row, node, errors):
        """Reads first, without holding the database, then writes everything in one transaction."""
        reading = Reading(self, row, node)
        for error in errors:
            reading.failed(" ".join(map(str, error["path"][2:])), graphql_problem([error]))
        try:
            reading.read()
        finally:  # what was read before GitHub asked to stop is kept
            with self.store.writing():
                reading.save()
            self.result.collected += 1


class Reading:
    """Everything about one repository, before it is written."""

    def __init__(self, collection, row, node):
        self.client, self.store, self.login = collection.client, collection.store, collection.login
        self.attempt = lambda what, action: collection._attempt(node["nameWithOwner"], what, action)
        self.failed = lambda what, reason: collection.result.failures.append((node["nameWithOwner"], what, str(reason)))
        self.row, self.node, self.name = row, node, node["nameWithOwner"]
        self.today = collection._today().isoformat()
        self.maintained = node.get("viewerPermission") in queries.CAN_PUSH
        self.no_traffic = "" if self.maintained else NOT_YOURS
        self.traffic, self.sources, self.activity = {}, {}, {}
        self.releases = self.past = None

    def read(self):
        if self.maintained:
            for kind in ("views", "clones"):
                self.attempt(kind, lambda kind=kind: self._read_traffic(kind))
        if self.maintained and not self.no_traffic:
            for kind, path in (("referrer", "referrers"), ("page", "paths")):
                self.attempt(f"{path} of the traffic", lambda kind=kind, path=path: self._read_sources(kind, path))
        if dig(self.node, "releases", "totalCount"):
            self.attempt("releases", self._read_releases)
        if self.maintained:
            for source in ("issue", "pull"):
                self.attempt(f"activity of the {source}s", lambda source=source: self._read_activity(source))
        if self._past_is_missing():
            self.attempt("past", self._read_past)

    def _read_traffic(self, kind):
        try:
            answer = self.client.get(f"/repos/{self.name}/traffic/{kind}", per="day")
        except NotPermitted as reason:
            self.no_traffic = str(reason)
            return
        self.traffic[kind] = {
            "uniques": answer["uniques"],
            kind: [{name: line[name] for name in ("timestamp", "count", "uniques")} for line in answer[kind]],
        }

    def _read_sources(self, kind, path):
        name = {"referrer": "referrer", "page": "path"}[kind]
        rows = self.client.get(f"/repos/{self.name}/traffic/popular/{path}") or []
        self.sources[kind] = [(row[name], row["count"], row["uniques"]) for row in rows]

    def _read_releases(self):
        pages = self.client.pages(f"/repos/{self.name}/releases", per_page=100)
        self.releases = [release for page in pages for release in page]

    def _read_activity(self, source):
        query, connection, last = {
            "issue": (queries.ISSUES, "issues", "lastIssue"),
            "pull": (queries.PULLS, "pullRequests", "lastPull"),
        }[source]
        now, cursor = self.client.now, self.store.cursor(self.row["id"], source)
        since = cursor or stamp(now - FIRST_LOOK)
        latest = max((node["updatedAt"] for node in dig(self.node, last, "nodes") or []), default="")
        events, waiting = [], {}
        if latest >= since:
            variables = {"id": self.node["id"], **({"since": since} if source == "issue" else {})}
            for item in self.client.connection(query, "node", connection, **variables):
                if item["updatedAt"] < since:
                    break
                self._complete_comments(item, since)
                events += queries.events(item, source, self.login)
                waiting[item["url"]] = queries.waiting(item, source, self.login, self.row["id"], self.name)
        self.activity[source] = events, waiting, stamp(now - OVERLAP)

    def _complete_comments(self, item, since):
        """The question gives the last 100 comments; an issue may have received more since the last time."""
        comments = item["comments"]
        while comments["pageInfo"]["hasPreviousPage"] and comments["nodes"][0]["createdAt"] >= since:
            before = comments["pageInfo"]["startCursor"]
            data, errors = self.client.graphql(queries.EARLIER_COMMENTS, id=item["id"], before=before)
            earlier = dig(data, "node", "comments")
            if not earlier:
                raise graphql_problem(errors)
            comments = {"pageInfo": earlier["pageInfo"], "nodes": earlier["nodes"] + comments["nodes"]}
        item["comments"] = comments

    # ------------------------------------------------------------------------ the past

    def _past_is_missing(self):
        """At the first collection, and after days without collection."""
        if not self.row["past_until"]:
            return True
        yesterday = (self.client.now - timedelta(days=1)).date().isoformat()
        last = self.store.value("SELECT max(day) FROM counts WHERE repository = ?", self.row["id"])
        return max(last or "", self.row["past_until"]) < yesterday

    def _read_past(self):
        """Stars, forks, issues and pull requests have dates: their totals of any day can be rebuilt.

        Each kind that was recovered has at least the day of the creation; the others stay unknown.
        """
        created = self.node["createdAt"][:10]
        totals = {
            "stars": self.node.get("stargazerCount"),
            "forks": self.node.get("forkCount"),
            "issues": dig(self.node, "everyIssue", "totalCount"),
            "pulls": dig(self.node, "everyPull", "totalCount"),
        }
        past = {}
        for kind, total in totals.items():
            if total is None or (total > PAST_LIMIT and kind != "stars"):
                continue
            opened, closed = Counter({created: 0}), Counter()
            if total and kind == "stars":
                opened.update(self._star_history())
            elif total:
                self._count_dates(kind, opened, closed)
            past |= {kind: opened, f"{kind} closed": closed}
        self.past = past

    def _star_history(self):
        given = {}
        for page in self.client.pages(f"/repos/{self.name}/stargazers/history", per_page=30):
            for week in page:
                start = datetime.fromtimestamp(week["week"], timezone.utc).date()
                for offset, number in enumerate(week["days"]):
                    if number:
                        given[(start + timedelta(days=offset)).isoformat()] = number
            if not page or start.isoformat() < self.node["createdAt"][:10]:
                break
        return given

    def _count_dates(self, kind, opened, closed):
        connection = {"pulls": "pullRequests"}.get(kind, kind)
        for item in self.client.connection(queries.PAST[kind], "node", connection, id=self.node["id"]):
            opened[item["createdAt"][:10]] += 1
            if item.get("closedAt"):
                closed[item["closedAt"][:10]] += 1

    # ------------------------------------------------------------------------ writing

    def save(self):
        store, now = self.store, stamp(self.client.now)
        facts = {**queries.repository_facts(self.node), "no_traffic": self.no_traffic}
        repository = store.save_repository(facts)
        for kind, answer in self.traffic.items():
            store.save_traffic(repository, kind, answer, now)
        for kind, rows in self.sources.items():
            store.save_sources(repository, kind, self.today, rows)
        counts = queries.repository_counts(self.node)
        if self.releases is not None:
            counts["downloads"] = store.save_releases(repository, self.today, self.releases)
        elif dig(self.node, "releases", "totalCount") == 0:
            counts["downloads"] = store.save_releases(repository, self.today, [])
        store.save_counts(repository, self.today, counts)
        if self.past is not None:
            store.save_past(repository, self.past, self.today)
        for source, (events, waiting, until) in self.activity.items():
            store.save_activity(repository, source, events, waiting, until)
        if self.maintained and "statusCheckRollup" in (dig(self.node, "defaultBranchRef", "target") or {}):
            store.replace_attention("failed", queries.failed_tests(self.node, repository), repository)


def find_by_name(client, name):
    """What GitHub says of owner/name. Raises NotFound if there is no such repository."""
    owner, _, short = name.partition("/")
    data, errors = client.graphql(queries.BY_NAME, owner=owner, name=short)
    if not data.get("repository"):
        raise graphql_problem(errors)
    return data["repository"]


# ---------------------------------------------------------------------------- without a collection


@dataclass
class Account:
    """The account that is signed in, for the first-run page and for the preferences."""

    login: str = ""
    origin: str = ""  # where the sign-in comes from
    organisations: list = field(default_factory=list)
    missing: str = ""  # rights that the sign-in does not have, and how to get them
    problem: str = ""


def look_at_account(settings):
    """Who is signed in, and the repositories of this account, which are written in the history."""
    sign_in = signin.find()
    if not sign_in:
        return Account(problem="You are not signed in to GitHub.")
    store = open_history()
    try:
        client = Client(sign_in.token)
        collection = Collection(store, client, settings)
        organisations = collection.find_repositories()
        problem = "\n".join(reason for _, _, reason in collection.result.failures)
        return Account(collection.login, sign_in.origin, organisations, _missing(client.scopes), problem)
    except Problem as reason:
        return Account(origin=sign_in.origin, problem=str(reason))
    finally:
        store.close()


def _missing(scopes):
    """Fine-grained tokens do not tell their rights: then nothing is said here."""
    if scopes is None:
        return ""
    if "repo" not in scopes:
        only = "Private repositories" if "public_repo" in scopes else "The traffic of the repositories"
        return f"{only} cannot be read with this sign-in. To allow it: gh auth refresh --scopes repo"
    if not scopes & {"read:org", "write:org", "admin:org"}:
        return "Your organisations cannot be listed with this sign-in. To allow it: gh auth refresh --scopes read:org"
    return ""


def add_by_name(name):
    """Follows a repository of anyone, given as owner/name or by its address. Returns its exact name."""
    name = clones.repository_name(name.strip()) or name.strip().strip("/")
    if name.count("/") != 1:
        raise Problem("Write it as owner/name, or paste the address of its page.")
    sign_in = signin.find()
    if not sign_in:
        raise Problem(NO_SIGN_IN)
    node = find_by_name(Client(sign_in.token), name)
    store = open_history()
    try:
        with store.writing():
            store.save_repository({**queries.repository_facts(node), "choice": 1})
    finally:
        store.close()
    return node["nameWithOwner"]
