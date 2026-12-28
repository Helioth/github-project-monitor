"""One collection: reads GitHub, then writes the history, one repository after the other.

Only an answer writes data. What could not be read keeps its last known value and is recorded with
its reason; it is asked again at the next collection.
"""

import contextlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial

from . import config, past, queries, running, signin, words
from .github import Client, Failed, NotFound, NotPermitted, Problem, Stop, dig, graphql_problem
from .opening import make_copy, open_history
from .store import stamp

FIRST_LOOK = timedelta(days=90)  # how far back the issues are read the first time
OVERLAP = timedelta(minutes=10)  # read twice rather than never
BATCH = 10  # repositories in one question
NO_SIGN_IN = "You are not signed in to GitHub. See Preferences › Account, or run “gh auth login”."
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
        store = open_history(thorough=True)
        try:
            return _collect(store, settings or config.load())
        finally:
            store.close()


def _collect(store, settings):
    """Whatever its end, it is recorded with its reason."""
    started = stamp(datetime.now(timezone.utc))
    sign_in = signin.find()

    def record(result, login=None):
        finished, problem = stamp(datetime.now(timezone.utc)), result.problem or None
        store.save_run(started, finished, login, result.followed, result.collected, problem, result.failures)
        return result

    if not sign_in:
        return record(Result(problem=NO_SIGN_IN))
    collection = Collection(store, Client(sign_in.token), settings, running.report)
    try:
        collection.run()
    except Exception as error:  # of this computer: the disk is full…
        collection.result.problem = f"The program failed: {error or repr(error)}."
        with contextlib.suppress(sqlite3.Error):
            record(collection.result, collection.login)
        raise
    return record(collection.result, collection.login)


class Collection:
    def __init__(self, store, client, settings, report=lambda *_: None):
        self.store, self.client, self.settings, self.report = store, client, settings, report
        self.result = Result()
        self.login = None
        self.today = []  # (our number, answer of GitHub) of the repositories that were read

    def run(self):
        """GitHub never makes it raise: the reasons are in the result."""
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
            self._read_past()
        except Problem as reason:
            self.result.problem = str(reason)
        if self.result.collected:
            try:
                make_copy(self.store, self.client.now.date())
            except (sqlite3.Error, OSError) as error:  # what was read is in the history all the same
                self._failed("This computer", "daily copy of the history", words.reason(error))

    def _attempt(self, name, what, action):
        """What the action returns, or None after having recorded why it failed."""
        try:
            return action()
        except Stop:
            raise
        except Problem as reason:
            self._failed(name, what, reason)
        except (AttributeError, KeyError, TypeError, ValueError, sqlite3.IntegrityError) as error:
            self._failed(name, what, f"GitHub gave an unexpected answer ({error!r}).")
        return None

    def _failed(self, name, what, reason):
        self.result.failures.append((name, what, str(reason)))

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
        refused = []
        nodes = list(
            self.client.connection(queries.OWNED, "repositoryOwner", "repositories", refused=refused, login=account)
        )
        with self.store.writing():
            for node in nodes:
                self.store.save_repository(queries.repository_facts(node))
        if refused:
            raise graphql_problem(refused)

    def _mark_gone(self, row):
        """Only for what GitHub does not find. Absent from a list, it may have been refused or transferred."""
        with self.store.writing():
            self.store.mark_gone(row["id"], self.client.now.date().isoformat())

    def _identify(self, row):
        """Finds a repository that is known by its name only, maybe a former one."""
        try:
            node = find_by_name(self.client, row["name"])
        except NotFound:
            self._mark_gone(row)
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
        refused = []
        items = [
            queries.asked(
                item, self.login, self.store.find(item["repository"]["databaseId"], item["repository"]["nameWithOwner"])
            )
            for item in self.client.connection(queries.SEARCH, "search", refused=refused, query=query)
        ]
        with self.store.writing():
            if not refused:
                self.store.replace_attention(kind, items)
            else:  # those that are missing may still be there
                self.store.add_attention(kind, items)
        if refused:
            raise graphql_problem(refused)

    # ------------------------------------------------------------------------ one repository

    def _read_batch(self, rows, position):
        self.report(position, self.result.followed, rows[0]["name"].split("/")[-1])
        try:
            data, errors = self.client.graphql(queries.DETAILS, ids=[row["node_id"] for row in rows])
            nodes = data["nodes"]
        except Stop:
            raise
        except Problem as reason:
            if len(rows) > 1:  # one of them may be the reason
                for index, row in enumerate(rows):
                    self._read_batch([row], position + index)
            else:
                self._failed(rows[0]["name"], "everything", reason)
            return
        for index, (row, node) in enumerate(zip(rows, nodes)):
            self.report(position + index, self.result.followed, row["name"].split("/")[-1])
            own = [error for error in errors if (error.get("path") or [])[:2] == ["nodes", index]]
            if node:
                self._attempt(row["name"], "everything", lambda row=row, node=node, own=own: self._read(row, node, own))
            elif any(error.get("type") == "NOT_FOUND" for error in own):
                self._mark_gone(row)
            else:
                self._failed(row["name"], "everything", graphql_problem(own))

    def _read(self, row, node, errors):
        """Reads first, without holding the database, then writes everything in one transaction."""
        reading = Reading(self, row, node, {error["path"][2] for error in errors if len(error["path"]) > 2})
        for error in errors:
            self._failed(node["nameWithOwner"], " ".join(map(str, error["path"][2:])), graphql_problem([error]))
        try:
            reading.read()
        finally:  # what was read before GitHub asked to stop is kept
            with self.store.writing():
                repository = reading.save()
            self.result.collected += 1
            self.today.append((repository, node))

    def _read_past(self):
        """Last, since it may take many requests."""
        for position, (repository, node) in enumerate(self.today):
            name = node["nameWithOwner"]
            self.report(position, len(self.today), f"the past of {name.split('/')[-1]}")
            past.recover(self.client, self.store, repository, node, partial(self._attempt, name))


class Reading:
    """Everything about one repository, before it is written."""

    def __init__(self, collection, row, node, refused):
        self.client, self.store, self.login = collection.client, collection.store, collection.login
        self.attempt = partial(collection._attempt, node["nameWithOwner"])
        self.failed = partial(collection._failed, node["nameWithOwner"])
        self.row, self.node, self.name = row, node, node["nameWithOwner"]
        self.refused = refused  # what GitHub did not tell about it
        self.maintained = node.get("viewerPermission") in queries.CAN_PUSH
        self.no_traffic = "" if self.maintained else NOT_YOURS
        self.traffic, self.sources, self.activity, self.lost = {}, {}, {}, []
        self.releases = None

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
            self.attempt("what waits for an answer", self._look_for_the_lost)

    def _read_traffic(self, kind):
        try:
            answer = self.client.get(f"/repos/{self.name}/traffic/{kind}", per="day")
        except NotPermitted as reason:
            self.no_traffic = str(reason)
            return
        lines = [(line["timestamp"][:10], int(line["count"]), int(line["uniques"])) for line in answer[kind]]
        self.traffic[kind] = answer["uniques"], lines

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
        events, waiting, refused = [], {}, []
        if latest >= since or last in self.refused:
            variables = {"id": self.node["id"], **({"since": since} if source == "issue" else {})}
            for item in self.client.connection(query, "node", connection, refused=refused, **variables):
                if item["updatedAt"] < since:
                    break
                self._complete(item, "comments", since)
                if source == "pull":
                    self._complete(item, "reviews", since)
                    for review in filter(None, item["reviews"]["nodes"]):
                        self._complete(review, "comments", since)
                events += queries.events(item, source, self.login)
                waiting[item["url"]] = queries.waiting(item, source, self.login, self.row["id"], self.name)
        if refused:  # the same days are read again next time
            self.failed(f"part of the {source}s", graphql_problem(refused))
        self.activity[source] = events, waiting, None if refused else stamp(now - OVERLAP)

    def _complete(self, item, what, since):
        """A question gives the last comments or reviews only; there may be more of them since the last time."""
        part = item[what]
        while part["pageInfo"]["hasPreviousPage"] and all(word["createdAt"] >= since for word in part["nodes"] if word):
            before = part["pageInfo"]["startCursor"]
            data, errors = self.client.graphql(queries.EARLIER[what], id=item["id"], before=before)
            earlier = dig(data, "node", what)
            if not earlier:
                raise graphql_problem(errors)
            part = {"pageInfo": earlier["pageInfo"], "nodes": earlier["nodes"] + part["nodes"]}
        item[what] = part

    def _look_for_the_lost(self):
        """An issue that was deleted, transferred or made a discussion does not wait any more."""
        read = {url for _, waiting, _ in self.activity.values() for url in waiting}
        waiting = {url.rsplit("/", 1)[-1]: url for url in self.store.waiting(self.row["id"]) if url not in read}
        if waiting:
            data, errors = self.client.graphql(queries.presence(waiting), id=self.node["id"])
            absent = {error["path"][-1] for error in errors if error.get("type") == "NOT_FOUND"}
            for number, url in waiting.items():
                found = dig(data, "node", f"n{number}", "url")
                if f"n{number}" in absent or (found and found.rsplit("/", 1)[-1] != number):
                    self.lost.append(url)

    # ------------------------------------------------------------------------ writing

    def save(self):
        """Writes what was read. Returns our number of the repository."""
        store, now, today = self.store, stamp(self.client.now), self.client.now.date().isoformat()
        facts = {**queries.repository_facts(self.node), "no_traffic": self.no_traffic}
        repository = store.save_repository(facts)
        for kind, (people, lines) in self.traffic.items():
            store.save_traffic(repository, kind, people, lines, now)
        for kind, rows in self.sources.items():
            store.save_sources(repository, kind, today, rows)
        counts = queries.repository_counts(self.node)
        if self.releases is not None:
            counts["downloads"] = store.save_releases(repository, today, self.releases)
        elif dig(self.node, "releases", "totalCount") == 0:
            counts["downloads"] = store.save_releases(repository, today, [])
        store.save_counts(repository, today, counts)
        for source, (events, waiting, until) in self.activity.items():
            store.save_activity(repository, source, events, waiting, until)
        store.remove_waiting(self.lost)
        if not self.maintained:  # any more: this is up to others
            store.replace_attention("waiting", [], repository)
        if "defaultBranchRef" not in self.refused:
            failed = queries.failed_tests(self.node, repository) if self.maintained else []
            store.replace_attention("failed", failed, repository)
        return repository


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
    """Follows a repository of anyone, given as owner/name or by any of its addresses. Returns its exact name."""
    address = re.sub(r"^(?:[a-z+]+://)?(?:[^@/]+@)?(?:www\.)?github\.com[/:]", "", name.strip(), flags=re.IGNORECASE)
    found = re.match(r"([\w.-]+/[\w.-]+?)(?:\.git)?(?:[/?#]|$)", address)
    if not found or (address.count("/") > 1 and address == name.strip()):
        raise Problem("Write it as owner/name, or paste the address of its page on GitHub.")
    sign_in = signin.find()
    if not sign_in:
        raise Problem(NO_SIGN_IN)
    node = find_by_name(Client(sign_in.token), found[1])
    store = open_history()
    try:
        with store.writing():
            store.save_repository({**queries.repository_facts(node), "choice": 1})
    finally:
        store.close()
    return node["nameWithOwner"]
