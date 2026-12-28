"""An invented GitHub on this computer, whose content, clock and failures are decided by the tests."""

import contextlib
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401  (tells where the program is)

from gpm import queries

numbers = count(1000)


def stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGitHub:
    def __init__(self, login="octo", now="2026-06-15T08:00:00Z"):
        self.login = login
        self.organisations = {}  # name: its repositories are named name/…
        self.now = datetime.fromisoformat(now.replace("Z", "+00:00"))
        self.repositories = {}
        self.asked = {"review": [], "assigned": []}
        self.failures = {}  # {pattern: (status, message)} for the paths of REST and the names of GraphQL
        self.limit_after = None  # number of requests before the rate limit
        self.delay = 0
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def date_time_string(self, timestamp=None):
                return format_datetime(fake.now, usegmt=True)

            def do_GET(self):
                parts = urlsplit(self.path)
                parameters = {name: values[0] for name, values in parse_qs(parts.query).items()}
                self.reply(parts.path, lambda: fake.rest(parts.path, parameters))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name = NAMES[body["query"]]
                self.reply(name, lambda: fake.graphql(name, body["variables"]))

            def reply(self, name, answer):
                fake.requests.append(name)
                time.sleep(fake.delay)
                status, data, headers = fake.refusal(name) or answer()
                content = b"" if data is None else json.dumps(data).encode()
                self.send_response(status)
                for header, value in headers.items():
                    self.send_header(header, value)
                self.send_header("Content-Length", str(len(content)))
                with contextlib.suppress(BrokenPipeError):  # the program was killed by a test
                    self.end_headers()
                    self.wfile.write(content)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ------------------------------------------------------------------------ content

    def add(self, name, **values):
        repository = {
            "id": next(numbers), "created": "2025-01-01", "private": False, "fork": False, "archived": False,
            "permission": "ADMIN", "stars": {}, "watchers": 1, "forks": [], "issues": [], "pulls": [],
            "releases": [], "views": {}, "clones": {}, "referrers": [], "paths": [], "tests": None,
        }  # fmt: skip
        repository.update(values)
        self.repositories[name] = repository
        return repository

    def rename(self, old, new):
        self.repositories[new] = self.repositories.pop(old)

    def advance(self, **duration):
        self.now += timedelta(**duration)

    def ago(self, **duration):
        return stamp(self.now - timedelta(**duration))

    def day(self, number):
        """The day it was, so many days ago."""
        return (self.now - timedelta(days=number)).date().isoformat()

    # ------------------------------------------------------------------------ answers

    def refusal(self, name):
        if self.limit_after is not None and len(self.requests) > self.limit_after:
            reset = str(int(time.time()) + 1800)
            headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}
            return 403, {"message": "API rate limit exceeded for user ID 1."}, headers
        for pattern, (status, message) in self.failures.items():
            if re.search(pattern, name):
                return status, {"message": message}, {}
        return None

    def rest(self, path, parameters):
        found = re.fullmatch(r"/repos/([^/]+/[^/]+)/(.+)", path)
        repository = self.repositories.get(found[1]) if found else None
        if not repository:
            return 404, {"message": "Not Found"}, {}
        what = found[2]
        if what.startswith("traffic/") and repository["permission"] not in queries.CAN_PUSH:
            return 403, {"message": "Must have push access to repository"}, {}
        if what in ("traffic/views", "traffic/clones"):
            return 200, self.traffic(repository, what.split("/")[1]), {}
        if what.startswith("traffic/popular/"):
            return 200, repository[what.split("/")[-1]], {}
        if what == "stargazers/history":
            return 200, self.star_history(repository), {}
        page, size = int(parameters.get("page", 1)), int(parameters["per_page"])
        rows = repository[what]
        following = f'<{self.address}{path}?per_page={size}&page={page + 1}>; rel="next"'
        return 200, rows[(page - 1) * size : page * size], {"Link": following} if page * size < len(rows) else {}

    def traffic(self, repository, kind):
        """Fourteen lines up to yesterday, whatever the date of the creation."""
        known = repository[kind]
        lines = [{"timestamp": f"{self.day(n)}T00:00:00Z", "count": 0, "uniques": 0} for n in range(14, 0, -1)]
        for line in lines:
            line["count"], line["uniques"] = known.get(line["timestamp"][:10], (0, 0))
        if isinstance(known.get("missing"), set):
            lines = [line for line in lines if line["timestamp"][:10] not in known["missing"]]
        return {"count": 0, "uniques": known.get("different", 0), kind: lines}

    def star_history(self, repository):
        weeks = {}
        for day, number in repository["stars"].items():
            moment = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
            offset = (moment.weekday() + 1) % 7  # weeks start on Sunday
            days = weeks.setdefault(int((moment - timedelta(days=offset)).timestamp()), [0] * 7)
            days[offset] += number
        return [{"week": week, "total": sum(days), "days": days} for week, days in sorted(weeks.items(), reverse=True)]

    def graphql(self, name, variables):
        errors = []
        data = getattr(self, f"graphql_{name}")(errors, **variables)
        return 200, {"data": data, **({"errors": errors} if errors else {})}, {}

    def graphql_viewer(self, _errors):
        return {"viewer": {"login": self.login, "organizations": {"nodes": [{"login": o} for o in self.organisations]}}}

    def graphql_owned(self, _errors, login, cursor=None):
        owned = [self.node(name) for name in self.repositories if name.startswith(f"{login}/")]
        return {"repositoryOwner": {"repositories": page(owned, cursor, 100)}}

    def graphql_by_name(self, errors, owner, name):
        found = f"{owner}/{name}"
        for old, new in getattr(self, "redirections", {}).items():
            found = new if found == old else found
        if found not in self.repositories:
            errors.append({"type": "NOT_FOUND", "path": ["repository"], "message": "Could not resolve"})
        return {"repository": self.node(found)}

    def graphql_details(self, errors, ids):
        names = {f"R_{repository['id']}": name for name, repository in self.repositories.items()}
        nodes = []
        for index, identifier in enumerate(ids):
            name = names.get(identifier)
            node = self.node(name)
            for part in self.repositories[name].get("forbidden", []) if name else []:
                node[part] = None
                errors.append({"type": "FORBIDDEN", "path": ["nodes", index, part], "message": "No access"})
            if not name:
                errors.append({"type": "NOT_FOUND", "path": ["nodes", index], "message": "Could not resolve"})
            nodes.append(node)
        return {"nodes": nodes}

    def node(self, name):
        if name not in self.repositories:
            return None
        repository = self.repositories[name]
        opened = {kind: [i for i in repository[kind] if not i.get("closedAt")] for kind in ("issues", "pulls")}
        state = repository["tests"]
        updated = {k: sorted((i["updatedAt"] for i in repository[k]), reverse=True)[:1] for k in ("issues", "pulls")}
        commit = {
            "oid": repository.get("commit", "c0ffee"),
            "committedDate": repository.get("committed", "2026-06-01T00:00:00Z"),
            "statusCheckRollup": {"state": state} if state else None,
        }
        return {
            "databaseId": repository["id"], "id": f"R_{repository['id']}", "nameWithOwner": name,
            "description": "An invented project", "createdAt": f"{repository['created']}T10:00:00Z",
            "isPrivate": repository["private"], "isFork": repository["fork"], "isArchived": repository["archived"],
            "viewerPermission": repository["permission"],
            "stargazerCount": sum(repository["stars"].values()) - repository.get("unstarred", 0),
            "forkCount": len(repository["forks"]), "watchers": {"totalCount": repository["watchers"]},
            "issues": {"totalCount": len(opened["issues"])}, "pullRequests": {"totalCount": len(opened["pulls"])},
            "everyIssue": {"totalCount": len(repository["issues"])},
            "everyPull": {"totalCount": len(repository["pulls"])},
            "releases": {"totalCount": len(repository["releases"])},
            "lastIssue": {"nodes": [{"updatedAt": at} for at in updated["issues"]]},
            "lastPull": {"nodes": [{"updatedAt": at} for at in updated["pulls"]]},
            "defaultBranchRef": {"name": "main", "target": commit} if not repository.get("empty") else None,
        }  # fmt: skip

    def _by_id(self, identifier):
        return next(r for r in self.repositories.values() if f"R_{r['id']}" == identifier)

    def graphql_forks(self, _errors, id, cursor=None):
        rows = [{"createdAt": f"{day}T10:00:00Z"} for day in self._by_id(id)["forks"]]
        return {"node": {"forks": page(rows, cursor, 100)}}

    def graphql_issues(self, _errors, id, cursor=None):
        return {"node": {"issues": page(self._by_id(id)["issues"], cursor, 100)}}

    def graphql_pulls(self, _errors, id, cursor=None):
        return {"node": {"pullRequests": page(self._by_id(id)["pulls"], cursor, 100)}}

    def graphql_issues_activity(self, _errors, id, since, cursor=None):
        rows = [with_last_comments(item) for item in self._by_id(id)["issues"] if item["updatedAt"] >= since]
        return {"node": {"issues": page(latest_first(rows), cursor, 50)}}

    def graphql_pulls_activity(self, _errors, id, cursor=None):
        rows = [with_last_comments(item) for item in self._by_id(id)["pulls"]]
        return {"node": {"pullRequests": page(latest_first(rows), cursor, 20)}}

    def graphql_earlier_comments(self, _errors, id, before):
        everything = [item for r in self.repositories.values() for item in r["issues"] + r["pulls"]]
        item = next(item for item in everything if item["id"] == id)
        return {"node": {"comments": last_comments(item["comments"], int(before))}}

    def graphql_search(self, _errors, query, cursor=None):
        kind = next(kind for kind, text in queries.SEARCHES.items() if text == query)
        return {"search": page(self.asked[kind], cursor, 50)}


NAMES = {
    queries.VIEWER: "viewer", queries.OWNED: "owned", queries.BY_NAME: "by_name", queries.DETAILS: "details",
    queries.PAST["forks"]: "forks", queries.PAST["issues"]: "issues", queries.PAST["pulls"]: "pulls",
    queries.ISSUES: "issues_activity", queries.PULLS: "pulls_activity",
    queries.EARLIER_COMMENTS: "earlier_comments", queries.SEARCH: "search",
}  # fmt: skip


def page(rows, cursor, size):
    start = int(cursor or 0)
    end = start + size
    return {"nodes": rows[start:end], "pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)}}


def latest_first(rows):
    return sorted(rows, key=lambda item: item["updatedAt"], reverse=True)


def last_comments(comments, before):
    start = max(0, before - 100)
    return {"nodes": comments[start:before], "pageInfo": {"hasPreviousPage": start > 0, "startCursor": str(start)}}


def with_last_comments(item):
    return {**item, "comments": last_comments(item["comments"], len(item["comments"]))}


def word(author, at, association="NONE", text="Some text"):
    """What someone says; the association is NONE for a stranger, OWNER for the owner."""
    number = next(numbers)
    return {
        "id": f"N_{number}",
        "url": f"https://github.com/octo/tool/issues/1#issuecomment-{number}",
        "author": {"__typename": "Bot" if author.endswith("[bot]") else "User", "login": author} if author else None,
        "authorAssociation": association,
        "createdAt": at,
        "bodyText": text,
    }


def issue(author, at, comments=(), title="It crashes", closed=None, reviews=(), association="NONE", name="octo/tool"):
    """An issue, or a pull request: the difference is the list where it is put."""
    number = next(numbers)
    said = [at, *(c["createdAt"] for c in (*comments, *reviews)), *([closed] if closed else [])]
    return {
        **word(author, at, association),
        "number": number,
        "title": title,
        "url": f"https://github.com/{name}/issues/{number}",
        "state": "CLOSED" if closed else "OPEN",
        "closedAt": closed,
        "updatedAt": max(said),
        "comments": list(comments),
        "reviews": {"nodes": list(reviews)},
        "repository": {"databaseId": None, "nameWithOwner": name},
    }


def release(tag, day, *downloads):
    """A release; each number of downloads is a file, with its own identifier."""
    assets = [{"id": next(numbers), "name": f"file-{n}.zip", "download_count": d} for n, d in enumerate(downloads)]
    return {
        "tag_name": tag,
        "name": f"Tool {tag}",
        "draft": False,
        "published_at": f"{day}T12:00:00Z",
        "assets": assets,
    }
