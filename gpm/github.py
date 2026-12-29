"""Questions to GitHub. Only an answer is returned; everything else is an exception with its reason.

A request that was refused says nothing about the data: the caller must keep what it knows.
"""

import base64
import contextlib
import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import VERSION, words

GITHUB = "https://api.github.com"
API = os.environ.get("GPM_GITHUB_API", GITHUB)  # the tests have their own
API_VERSION = "2026-03-10"
TIMEOUT = 30
RETRIES = 2, 6  # seconds before asking again after a temporary failure
TOO_FAST = "GitHub asks to go slower"


class Problem(Exception):
    """Why something could not be read, in plain words."""


class NotPermitted(Problem):
    pass


class NotInPlan(NotPermitted):
    """The plan of the account does not include it."""


class NotFound(Problem):
    pass


class Failed(Problem):
    """A failure of GitHub that should not last."""


class Stop(Problem):
    """Nothing else can be read for now."""


class SignInRefused(Stop):
    pass


class Unreachable(Stop):
    pass


class RateLimited(Stop):
    """GitHub asks to wait."""


def problem(status, headers, message):
    """The meaning of a refusal."""
    limited = headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers
    if status in (403, 429) and (limited or "rate limit" in message.lower()):
        return RateLimited(_limit_text(headers))
    if status < 400:  # not followed: it would carry the token to an address that nobody checked
        return Problem("GitHub says that it has moved: the next collection will find it.")
    if status == 401:
        return SignInRefused("GitHub refused the sign-in. Sign in again: see Preferences › Account.")
    if status == 403:
        return _refusal(message)
    if status in (404, 410, 451):
        return NotFound("GitHub does not find it.")
    return Failed(f"GitHub answered with an error ({status}).")


def _refusal(message):
    """GitHub does not always explain it. A plan that has to be paid for is not a right that is missing."""
    if "upgrade to" in message.lower():
        return NotInPlan(f"{words.NOT_IN_PLAN}: {message}")
    return NotPermitted(f"GitHub does not allow it: {message}" if message else "GitHub does not allow it.")


def _limit_text(headers):
    """When GitHub can be asked again, in local time. It has a limit for an hour, and others for a minute."""
    now = datetime.now(timezone.utc)
    wait, reset = headers.get("retry-after", ""), headers.get("x-ratelimit-reset", "")
    until = now + timedelta(minutes=1)
    if wait.isdigit():
        until = now + timedelta(seconds=int(wait))
    elif reset.isdigit():
        until = max(until, datetime.fromtimestamp(int(reset), timezone.utc))
    if headers.get("x-ratelimit-remaining") == "0":
        return f"GitHub allows no more requests until {until.astimezone():%H:%M}."
    return f"{TOO_FAST}. It can be asked again at {until.astimezone():%H:%M}."


def elsewhere():
    """A warning if the questions, and the token with them, are not sent to GitHub."""
    return "" if API == GITHUB else f"The token is sent to {API}, as asked by GPM_GITHUB_API, and not to GitHub."


class Pace:
    """What GitHub works for one account in a minute, which is about the time that its answers take.

    Nothing waits as long as this is less than ``most`` seconds, with the requests that have no answer yet. Only one
    thread uses it at a time.
    """

    MINUTE, SOON = 60, 0.5  # seconds
    LEAST, LONGEST = 0.1, 10  # what an answer counts for: 900 are allowed in a minute, and GitHub gives up after 10 s

    def __init__(self, most):
        self.most = most
        self.spent = deque()  # (when an answer came, the seconds that it took) in the last minute
        self.asked = []  # when the requests that have no answer yet were sent

    def pause(self):
        """The seconds to wait before one more request."""
        now = time.monotonic()
        while self.spent and self.spent[0][0] <= now - self.MINUTE:
            self.spent.popleft()
        seconds = sum(taken for _, taken in self.spent)
        usual = seconds / len(self.spent) if self.spent else self.LONGEST
        if seconds + usual > self.most:
            return self.spent[0][0] + self.MINUTE - now
        # A request that has no answer yet is halfway, on average: a slow one counts before its answer
        seconds += sum(max(usual, min(2 * (now - start), self.LONGEST)) for start in self.asked)
        return self.SOON if seconds + usual > self.most else 0  # the next answers will tell

    def begin(self, start):
        self.asked.append(start)

    def end(self, start, answered):
        """GitHub answers even when it is too slow. Without an answer, the network failed, and GitHub did not work."""
        now = time.monotonic()
        self.asked.remove(start)
        if answered:
            self.spent.append((now, min(max(now - start, self.LEAST), self.LONGEST)))

    def add(self, spent):
        """What was spent by others: this clock is the same for every program, until the computer starts again."""
        now = time.monotonic()
        known = {(moment, seconds) for moment, seconds in spent if now - self.MINUTE < moment <= now}
        self.spent = deque(sorted(known.union(self.spent)))


class Client:
    """Reads GitHub with a token. Several threads may use it at the same time.

    The connections stay open from one request to the next: opening one takes half as long as an answer. Every request
    only reads: it can be sent twice.
    """

    def __init__(self, token, pauses=RETRIES):
        self.pauses = pauses
        self.paces, self.turn = (Pace(80), Pace(50)), threading.Lock()  # all, and GraphQL. GitHub allows 90 and 60
        self.now = datetime.now(timezone.utc)  # then the clock of GitHub, after each answer
        self.scopes = None  # rights of the token, when GitHub tells them
        self.left = {}  # requests that are still allowed, for “core” (REST) and “graphql”
        self.stopped, self.over = None, threading.Event()  # the reason why nothing else is asked, and that there is one
        self.answered = lambda: None  # called after each answer
        self.paused = lambda seconds: None  # called while GitHub allows nothing more for so long
        self.idle = []  # connections that are open, and that no thread uses
        self._headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": f"GitHub-Project-Monitor/{VERSION}",
            "X-GitHub-Api-Version": API_VERSION,
        }

    def stop(self, reason):
        """For every thread, even if it is waiting. The first reason counts."""
        self.stopped = self.stopped or reason
        self.over.set()

    def close(self):
        while self.idle:
            with contextlib.suppress(IndexError):  # another thread has just taken it
                self.idle.pop().close()

    def _connect(self):
        """Through the proxy that the environment gives, if there is one."""
        to = urllib.parse.urlsplit(API)
        if to.scheme == "http":  # that of the tests
            return http.client.HTTPConnection(to.hostname, to.port, timeout=TIMEOUT)
        proxy = urllib.request.getproxies().get("https")
        if not proxy or urllib.request.proxy_bypass(to.hostname):
            return http.client.HTTPSConnection(to.hostname, to.port, timeout=TIMEOUT)
        through, headers = urllib.parse.urlsplit(proxy if "://" in proxy else f"http://{proxy}"), {}
        if through.username:
            who = f"{urllib.parse.unquote(through.username)}:{urllib.parse.unquote(through.password or '')}"
            headers["Proxy-Authorization"] = f"Basic {base64.b64encode(who.encode()).decode()}"
        connection = http.client.HTTPSConnection(through.hostname, through.port, timeout=TIMEOUT)
        connection.set_tunnel(to.hostname, to.port, headers)
        return connection

    def _ask(self, address, body=None):
        """The answer, as (data, headers). Asks again after a temporary failure."""
        for pause in (*self.pauses, None):
            try:
                return self._ask_once(address, body)
            except Problem as reason:
                if pause is None or not isinstance(reason, (Failed, Unreachable)):
                    if isinstance(reason, Stop):
                        self.stop(reason)
                    raise
                self.over.wait(pause)

    def _begin(self, paces):
        """Waits until GitHub allows one more request, which begins. Raises the reason if nothing else is asked."""
        while not self.stopped:
            with self.turn:
                seconds, now = max(pace.pause() for pace in paces), time.monotonic()
                if not seconds:
                    for pace in paces:
                        pace.begin(now)
                    return now
            self.paused(seconds)
            self.over.wait(min(seconds, Pace.SOON))
        raise self.stopped

    def _ask_once(self, address, body):
        paces = self.paces if body else self.paces[:1]
        start, answer = self._begin(paces), None
        try:
            answer = self._exchange(address, json.dumps(body).encode() if body else None)
        finally:
            with self.turn:
                for pace in paces:
                    pace.end(start, bool(answer))
        status, headers, content = answer
        if not 200 <= status < 300:
            raise problem(status, headers, _message(content))
        self._listen(headers)
        self.answered()
        try:
            return (json.loads(content) if content else None), headers
        except ValueError:
            raise Failed("GitHub gave an answer that cannot be read.") from None

    def _exchange(self, address, data):
        """The status, the headers and the content of an answer."""
        place = f"/{address.split('/', 3)[3]}"
        headers = {**self._headers, "Content-Type": "application/json"} if data else self._headers
        while True:
            try:
                connection, kept = self.idle.pop(), True
            except IndexError:
                connection, kept = self._connect(), False
            try:
                connection.request("POST" if data else "GET", place, data, headers)
                answer = connection.getresponse()
                content = answer.read()
            except (OSError, http.client.HTTPException) as error:
                connection.close()
                self.close()  # the others are probably in the same state
                if kept and not isinstance(error, socket.timeout):  # GitHub had closed it meanwhile
                    continue
                raise Unreachable(f"GitHub could not be reached ({error}).") from None
            self.idle.append(connection)
            return answer.status, _lower(answer.headers), content

    def _listen(self, headers):
        with contextlib.suppress(KeyError, TypeError, ValueError):
            self.now = parsedate_to_datetime(headers["date"]).astimezone(timezone.utc)
        with contextlib.suppress(KeyError, ValueError):
            self.left[headers["x-ratelimit-resource"]] = int(headers["x-ratelimit-remaining"])
        if "x-oauth-scopes" in headers:
            self.scopes = {scope.strip() for scope in headers["x-oauth-scopes"].split(",") if scope.strip()}

    def get(self, path, **parameters):
        """The answer of the REST API; None if it is empty."""
        return self._ask(f"{API}{path}?{urllib.parse.urlencode(parameters)}")[0]

    def pages(self, path, **parameters):
        """The answers of the REST API, page after page."""
        address = f"{API}{path}?{urllib.parse.urlencode(parameters)}"
        while address:
            data, headers = self._ask(address)
            yield data or []
            following = re.search(r'<([^>]+)>; rel="next"', headers.get("link", ""))
            address = following[1] if following and following[1].startswith(f"{API}/") else None

    def graphql(self, question, **variables):
        """The answer of the GraphQL API, as (data, errors): it may be partial."""
        try:
            answer, headers = self._ask(f"{API}/graphql", {"query": question, "variables": variables})
        except NotFound:  # the address of the questions, and not what they are about
            raise Failed("GitHub did not answer the question.") from None
        answer = answer or {}
        errors = answer.get("errors") or []
        if any(error.get("type") == "RATE_LIMITED" for error in errors):
            self.stop(RateLimited(_limit_text(headers)))
            raise self.stopped
        if not answer.get("data"):
            raise graphql_problem(errors)
        return answer["data"], errors

    def connection(self, question, *path, refused, **variables):
        """The items of a list, page after page. The question takes a $cursor.

        GitHub may refuse some of them: the errors are added to the list ``refused``.
        """
        cursor = None
        while True:
            data, errors = self.graphql(question, cursor=cursor, **variables)
            part = dig(data, *path)
            if not part:
                raise graphql_problem(errors)
            refused += errors
            yield from filter(None, part["nodes"])
            if not part["pageInfo"]["hasNextPage"]:
                return
            cursor = part["pageInfo"]["endCursor"]


def graphql_problem(errors):
    """The meaning of the errors of a GraphQL answer."""
    kinds = {error.get("type") for error in errors}
    message = next((error["message"] for error in errors if error.get("message")), "")
    if "NOT_FOUND" in kinds:
        return NotFound("GitHub does not find it.")
    if kinds & {"FORBIDDEN", "INSUFFICIENT_SCOPES"}:
        return _refusal(message)
    return Failed(f"GitHub could not answer: {message or 'no explanation'}")


def dig(data, *path):
    """What is found by following the names, or None as soon as something is missing."""
    for name in path:
        data = data.get(name) if isinstance(data, dict) else None
    return data


def _lower(headers):
    return {name.lower(): value for name, value in (headers or {}).items()}


def _message(content):
    try:
        return str(json.loads(content).get("message", ""))
    except (ValueError, AttributeError):
        return ""
