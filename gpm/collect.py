"""One collection: several threads read GitHub, and one writes the history, one repository after the other.

Only an answer writes data. What could not be read keeps its last known value and is recorded with
its reason; it is asked again at the next collection.
"""

import contextlib
import math
import re
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial

from . import config, past, queries, running, signin, words
from .github import (
    TOO_FAST,
    Client,
    Failed,
    NotFound,
    NotInPlan,
    NotPermitted,
    Problem,
    SignInRefused,
    Stop,
    dig,
    graphql_problem,
)
from .opening import make_copy, open_history
from .store import stamp

FIRST_LOOK = timedelta(days=90)  # how far back the issues are read the first time
OVERLAP = timedelta(minutes=10)  # read twice rather than never
SEVERAL = 16  # repositories read at the same time. With more of them, what GitHub allows in a minute is spent sooner
CALM = timedelta(days=30)  # one at a time, after GitHub asked to go slower
QUESTIONS, BATCH = 8, 10  # to describe all the repositories; and how many of them in one question, at most
STEPS = 7  # usual number of them to read a repository, as long as its description is not known
NO_SIGN_IN = "You are not signed in to GitHub. See Preferences › Account, or run “gh auth login”."
NO_KEYRING = (
    "You are not signed in to GitHub, or your sign-in is in the keyring of the desktop, which can only be read while"
    " your session is open and this keyring unlocked. See Preferences › Account, or run “gh auth login”."
)
NOT_YOURS = "GitHub shows the traffic of a repository to its maintainers only."
# The right that a fine-grained token needs for each thing. For a classic one, it is always “repo”
RIGHTS = {
    "traffic": "Administration",
    "releases": "Contents",
    "issues": "Issues",
    "pull requests": "Pull requests",
    "tests of the branch": "Commit statuses",
}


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
        progress = running.Progress(stamp(datetime.now(timezone.utc)))
        progress.tell()
        store = open_history(thorough=True)
        try:
            return _collect(store, settings or config.load(), progress)
        finally:
            store.close()


def _collect(store, settings, progress):
    """Whatever its end, it is recorded with its reason."""
    started, sign_in = progress.told["started"], signin.find()

    def record(result, login=None):
        finished, problem = stamp(datetime.now(timezone.utc)), result.problem or None
        store.save_run(started, finished, login, result.followed, result.collected, problem, result.failures)
        return result

    if not sign_in:
        return record(Result(problem=NO_SIGN_IN if signin.keyring_can_be_read() else NO_KEYRING))
    with _asking(sign_in) as client:
        collection = Collection(store, client, settings, sign_in, progress)
        try:
            collection.run()
        except Exception as error:  # of this computer: the disk is full…
            collection.result.problem = f"The program failed: {error or repr(error)}."
            with contextlib.suppress(sqlite3.Error):
                record(collection.result, collection.login)
            raise
    return record(collection.result, collection.login)


@contextlib.contextmanager
def _asking(sign_in):
    """The client of GitHub, which knows what was asked a moment ago."""
    client = Client(sign_in.token)
    running.recall_spent(client.paces)
    try:
        yield client
    finally:
        client.close()
        running.keep_spent(client.paces)


class Collection:
    def __init__(self, store, client, settings, sign_in, progress=None):
        self.store, self.client, self.settings, self.sign_in = store, client, settings, sign_in
        self.progress = progress or running.Progress()
        client.answered, client.paused = self.progress.answered, self.progress.paused
        self.result = Result()
        self.login, self.unlisted = None, ""  # why your organisations could not be listed
        self.today = []  # (our number, answer of GitHub) of the repositories that were read
        asked = "SELECT count(*) FROM runs WHERE problem LIKE ? AND started > ?"
        calm = store.value(asked, f"{TOO_FAST}%", stamp(client.now - CALM))
        self.several = 1 if calm else SEVERAL

    def run(self):
        """GitHub never makes it raise: the reasons are in the result."""
        followed = []
        try:
            self.find_repositories()
            followed += [
                row
                for row in self.store.repositories()
                if row["node_id"] and config.is_followed(row, self.settings, self.login)
            ]
            self.result.followed = len(followed)
            read = self.store.last_complete()
            # What waits for the longest is first, in case GitHub stops the collection before the end
            self._read_figures(self._describe(sorted(followed, key=lambda row: read.get(row["id"], ""))))
            self._read_past()
            self.progress.end()
        except Problem as reason:
            self.result.problem = str(reason)
        order = {row["name"]: number for number, row in enumerate(followed)}
        self.result.failures.sort(key=lambda failure: (order.get(failure[0], -1), failure[1]))
        if self.result.collected:
            try:
                make_copy(self.store, self.client.now.date())
            except (sqlite3.Error, OSError) as error:  # what was read is in the history all the same
                self._failed("This computer", "daily copy of the history", words.reason(error))

    def _several(self, jobs):
        """Reads several things at a time, in threads, and writes each one here as soon as it is read.

        A job is (whose, what, function that reads, function that writes what the first one returned). When GitHub
        asks to stop, what has not begun is left out.
        """

        def read(name, what, action):
            with contextlib.suppress(Stop):  # the client knows it
                return None if self.client.stopped else self._attempt(name, what, action)

        with ThreadPoolExecutor(self.several) as pool:
            asked = {pool.submit(read, *job[:3]): job for job in jobs}
            try:
                for one in as_completed(asked):
                    (name, what, _, write), found = asked.pop(one), one.result()
                    if found is not None:
                        self._attempt(name, what, partial(write, found))
            except BaseException:  # of this computer: nothing more is asked for nothing
                self.client.stop(Stop("The program failed."))
                raise
        if self.client.stopped:
            raise self.client.stopped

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
        """Records once why something could not be read, and what to do about it. Returns this text."""
        text = str(reason)
        if isinstance(reason, NotInPlan):  # it will be the same every day: this is not a failure
            return text
        if isinstance(reason, NotPermitted):
            text = f"{text.rstrip('.')}. {self._how_to_allow(what, text)}".strip()
        if (name, what, text) not in self.result.failures:
            self.result.failures.append((name, what, text))
        return text

    def _how_to_allow(self, what, reason):
        """The right that the sign-in lacks, or nothing if this is not the reason."""
        right = next((right for part, right in RIGHTS.items() if what.endswith(part)), "")
        scopes = self.client.scopes
        if not right or "organization" in reason or scopes and "repo" in scopes:  # GitHub says what its owners decided
            return ""
        if scopes is not None:
            return self.sign_in.to_allow("repo")
        # A fine-grained token does not tell its rights, and never reads the checks of GitHub Actions
        also = ", which reads those of GitHub Actions too" if what.endswith("tests of the branch") else ""
        return (
            f"Give the token access to the repository, with the right to read “{right}”,"
            f" or {self.sign_in.with_github_cli()}{also}."
        )

    # ------------------------------------------------------------------------ which repositories

    def find_repositories(self):
        """Lists the repositories of your accounts. Returns the names of your organisations."""
        try:
            data, errors = self.client.graphql(queries.VIEWER)
            self.unlisted = str(graphql_problem(errors)) if errors else ""
        except NotPermitted as reason:
            data, self.unlisted = self.client.graphql(queries.LOGIN)[0], str(reason)
        viewer, accounts = data.get("viewer"), self.settings["accounts"]
        if not viewer:
            raise Failed("GitHub did not tell which account is signed in.")
        self.login = viewer["login"]
        organisations = [node["login"] for node in dig(viewer, "organizations", "nodes") or [] if node]
        if self.unlisted:  # those that you follow are read all the same
            organisations += sorted({name for name in accounts if accounts[name]} - {self.login, *organisations})
        self._several(
            (account, "repositories", partial(self._list, account), partial(self._save_list, account))
            for account in (self.login, *organisations)
            if accounts.get(account, account == self.login)
        )
        for row in self.store.repositories():
            if not row["node_id"]:
                self._attempt(row["name"], "repository", lambda row=row: self._identify(row))
        return organisations

    def _list(self, account):
        refused = []
        found = self.client.connection(queries.OWNED, "repositoryOwner", "repositories", refused=refused, login=account)
        return list(found), refused

    def _save_list(self, account, found):
        nodes, refused = found
        with self.store.writing():
            for node in nodes:
                self.store.save_repository(queries.repository_facts(node))
        if refused:
            self._failed(account, "repositories", graphql_problem(refused))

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

    def try_traffic(self):
        """Whether this sign-in may read the traffic, tried on one repository: one that was refused, if there is any."""
        yours = [
            row
            for row in self.store.repositories()
            if row["node_id"] and not row["gone"] and row["permission"] in queries.CAN_PUSH
            if config.is_followed(row, self.settings, self.login)
        ]
        if yours:
            name = min(yours, key=lambda row: not row["no_traffic"] or words.NOT_IN_PLAN in row["no_traffic"])["name"]
            with contextlib.suppress(Stop):  # it will be known another time
                self._attempt(name, "traffic", lambda: self.client.get(f"/repos/{name}/traffic/views", per="day"))

    # ------------------------------------------------------------------------ what is asked of you, and descriptions

    def _describe(self, followed):
        """Returns what is to be read of each repository. The answers tell how many requests this will take."""
        readings, size = {}, min(BATCH, math.ceil(len(followed) / QUESTIONS))
        jobs = [
            ("GitHub", queries.ASKED[kind], partial(self._step, self._ask, query), partial(self._save_asked, kind))
            for kind, query in queries.SEARCHES.items()
        ]
        for first in range(0, len(followed), size or 1):
            rows = followed[first : first + size]
            read, write = partial(self._step, self._look_at, rows), partial(self._prepare, readings)
            jobs.append((rows[0]["name"], "everything", read, write))
        self.progress.plan("figures", len(followed), len(jobs) + STEPS * len(followed))
        self._several(jobs)
        return [readings[row["id"]] for row in followed if row["id"] in readings]

    def _step(self, read, *values):
        with self.progress.step():
            return read(*values)

    def _ask(self, query):
        refused = []
        return list(self.client.connection(queries.SEARCH, "search", refused=refused, query=query)), refused

    def _save_asked(self, kind, found):
        nodes, refused = found
        items = [
            queries.asked(
                item, self.login, self.store.find(item["repository"]["databaseId"], item["repository"]["nameWithOwner"])
            )
            for item in nodes
        ]
        with self.store.writing():
            if not refused:
                self.store.replace_attention(kind, items)
            else:  # those that are missing may still be there
                self.store.add_attention(kind, items)
        if refused:
            self._failed("GitHub", queries.ASKED[kind], graphql_problem(refused))

    def _look_at(self, rows):
        """[(what we know of a repository, what GitHub says of it or None, its errors or the reason)]."""
        try:
            data, errors = self.client.graphql(queries.DETAILS, ids=[row["node_id"] for row in rows])
        except Stop:
            raise
        except Problem as reason:
            if len(rows) == 1:
                return [(rows[0], None, reason)]
            return [found for row in rows for found in self._look_at([row])]  # one of them may be the reason
        return [
            (row, node, [error for error in errors if (error.get("path") or [])[:2] == ["nodes", index]])
            for index, (row, node) in enumerate(zip(rows, data["nodes"]))
        ]

    def _prepare(self, readings, found):
        for row, node, errors in found:
            if node:
                readings[row["id"]] = Reading(self, row, node, errors)
            elif isinstance(errors, Problem):
                self._refused(row, errors)
            elif any(error.get("type") == "NOT_FOUND" for error in errors):
                self._mark_gone(row)
            else:
                self._refused(row, graphql_problem(errors))

    # ------------------------------------------------------------------------ the repositories

    def _refused(self, row, reason):
        """A whole repository, by an organisation for example. Its traffic is then being lost too."""
        text = self._failed(row["name"], "everything", reason)
        if isinstance(reason, NotPermitted) and row["permission"] in queries.CAN_PUSH:
            with self.store.writing():
                self.store.save_repository({**{key: row[key] for key in ("github_id", "name")}, "no_traffic": text})

    def _read_figures(self, readings):
        answers = sum(len(reading.steps) + reading.past for reading in readings)
        self.progress.plan("figures", len(readings), answers)
        self._several(
            (reading.name, "everything", partial(reading.read, self.progress), partial(self._save, reading))
            for reading in readings
        )

    def _save(self, reading, complete):
        """In one transaction: all that was read, even if GitHub asked to stop in the middle."""
        with self.store.writing():
            repository = reading.save()
            if complete:
                self.store.save_complete(repository, stamp(self.client.now))
        self.result.collected += complete
        self.today.append((repository, reading.node))
        self.progress.written(repository)

    def _read_past(self):
        """Last, since it may take many requests. Some of those that are allowed are left to the other programs."""
        now, allowed = self.client.now, self.client.left.get("graphql", math.inf) - past.RESERVE
        jobs, answers, left = [], 0, Counter()
        for number, node in sorted(self.today, key=lambda one: one[0]):  # not in the order of the answers
            for part in past.work(self.store, number, node, now):
                name, what, needed = node["nameWithOwner"], f"past of the {past.KINDS[part.kind]}", part.requests(now)
                if part.too_long:
                    with self.store.writing():
                        self.store.refuse_past(number, part.kind, part.total)
                elif part.kind != "stars" and needed > allowed:
                    self._failed(name, what, past.LATER)
                else:
                    allowed -= needed if part.kind != "stars" else 0
                    answers, left[number] = answers + needed, left[number] + 1
                    read = partial(self._read_part, part, needed)
                    jobs.append((name, what, read, partial(self._save_part, part, left)))
        if jobs:
            self.progress.plan("past", len(left), answers)
            self._several(jobs)

    def _read_part(self, part, needed):
        with self.progress.step(needed):
            return part.read(self.client)

    def _save_part(self, part, left, found):
        numbers, until = found
        with self.store.writing():
            self.store.save_past(part.repository, numbers, part.kind, until)
        left[part.repository] -= 1
        self.progress.written(part.repository, done=not left[part.repository])


class Reading:
    """What is read of one repository, before it is written. Only read() is called in another thread."""

    def __init__(self, collection, row, node, errors):
        self.client, self.store, self.login = collection.client, collection.store, collection.login
        self.name, self.row, self.node = node["nameWithOwner"], row, node
        self.attempt = partial(collection._attempt, self.name)
        self.failed = partial(collection._failed, self.name)
        self.refused = {error["path"][2] for error in errors if len(error["path"]) > 2}  # what GitHub did not tell
        for error in errors:
            what = queries.PARTS.get(error["path"][2] if len(error["path"]) > 2 else "", "some details")
            self.failed(what, graphql_problem([error]))
        if "viewerPermission" in self.refused:
            node["viewerPermission"] = row["permission"]
        self.maintained = node.get("viewerPermission") in queries.CAN_PUSH
        self.no_traffic = "" if self.maintained else NOT_YOURS
        self.traffic, self.sources, self.activity, self.lost = {}, {}, {}, []
        self.releases = None
        self.cursors = {source: self.store.cursor(row["id"], source) for source in ("issue", "pull")}
        self.waiting = self.store.waiting(row["id"])
        now = self.client.now
        self.past = sum(part.requests(now) for part in past.work(self.store, row["id"], node, now))
        self.steps = []  # about one request each
        if self.maintained:
            self.steps += [
                ("views", partial(self._read_traffic, "views")),
                ("clones", partial(self._read_traffic, "clones")),
                ("referring sites", partial(self._read_sources, "referrer", "referrers")),
                ("popular pages", partial(self._read_sources, "page", "paths")),
                ("issues", partial(self._read_activity, "issue")),
                ("pull requests", partial(self._read_activity, "pull")),
                ("what waits for an answer", self._look_for_the_lost),
            ]
        if dig(node, "releases", "totalCount"):
            self.steps.append(("releases", self._read_releases))

    def read(self, progress):
        """Each step goes on even if another one failed. Returns whether GitHub did not ask to stop before the end."""
        with contextlib.suppress(Stop):
            for what, action in self.steps:
                with progress.step():
                    self.attempt(what, action)
            return True
        return False

    def _read_traffic(self, kind):
        if self.no_traffic:  # refused a moment ago
            return
        try:
            answer = self.client.get(f"/repos/{self.name}/traffic/{kind}", per="day")
        except NotPermitted as reason:  # not a normal state for who maintains it: these days are being lost
            self.no_traffic = self.failed("traffic", reason)
            return
        lines = [(line["timestamp"][:10], int(line["count"]), int(line["uniques"])) for line in answer[kind]]
        self.traffic[kind] = answer["uniques"], lines

    def _read_sources(self, kind, path):
        if self.no_traffic:
            return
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
        now = self.client.now
        since = self.cursors[source] or stamp(now - FIRST_LOOK)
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
            self.failed(f"part of the {past.KINDS[f'{source}s']}", graphql_problem(refused))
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
        waiting = {url.rsplit("/", 1)[-1]: url for url in self.waiting if url not in read}
        if waiting:
            data, errors = self.client.graphql(queries.presence(waiting), id=self.node["id"])
            absent = {error["path"][-1] for error in errors if error.get("type") == "NOT_FOUND"}
            for number, url in waiting.items():
                found = dig(data, "node", f"n{number}", "url")
                if f"n{number}" in absent or (found and found.rsplit("/", 1)[-1] != number):
                    self.lost.append(url)
            others = [error for error in errors if error.get("type") != "NOT_FOUND"]
            if others:
                raise graphql_problem(others)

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
    daily: str = ""  # what to know about the daily collection with this sign-in


def look_at_account(settings):
    """Who is signed in, and the repositories of this account, which are written in the history."""
    sign_in = signin.find()
    if not sign_in:
        return Account(problem="You are not signed in to GitHub.")
    store = open_history()
    try:
        with _asking(sign_in) as client:
            collection = Collection(store, client, settings, sign_in)
            organisations = collection.find_repositories()
            if client.scopes is None or client.scopes & {"repo", "public_repo"}:  # else it is known, and said below
                collection.try_traffic()
        missing = _missing(client.scopes, sign_in)
        if collection.unlisted and not missing:
            missing = f"Your organisations cannot be listed with this sign-in. {collection.unlisted}"
        problem = "\n".join(words.failures(collection.result.failures))
        daily = signin.for_the_daily_collection(sign_in)
        return Account(collection.login, sign_in.origin, organisations, missing, problem, daily)
    except SignInRefused:
        text = f"GitHub refused the sign-in that comes from {sign_in.origin}. {sign_in.after_refusal()}"
        return Account(origin=sign_in.origin, problem=text)
    except Problem as reason:
        return Account(origin=sign_in.origin, problem=str(reason))
    finally:
        store.close()


def _missing(scopes, sign_in):
    """Fine-grained tokens do not tell their rights: then nothing is said here."""
    if scopes is None:
        return ""
    if "repo" not in scopes:
        only = "Private repositories" if "public_repo" in scopes else "The traffic of the repositories"
        return f"{only} cannot be read with this sign-in. {sign_in.to_allow('repo')}"
    if not scopes & {"read:org", "write:org", "admin:org"}:
        return f"Your organisations cannot be listed with this sign-in. {sign_in.to_allow('read:org')}"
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
    with _asking(sign_in) as client:
        node = find_by_name(client, found[1])
    store = open_history()
    try:
        with store.writing():
            store.save_repository({**queries.repository_facts(node), "choice": 1})
    finally:
        store.close()
    return node["nameWithOwner"]
