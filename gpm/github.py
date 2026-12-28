"""Questions to GitHub. Only an answer is returned; everything else is an exception with its reason.

A request that was refused says nothing about the data: the caller must keep what it knows.
"""

import contextlib
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import VERSION, words

GITHUB = "https://api.github.com"
API = os.environ.get("GPM_GITHUB_API", GITHUB)  # the tests have their own
API_VERSION = "2026-03-10"
TIMEOUT = 30
RETRIES = 2, 6  # seconds before asking again after a temporary failure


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
    """When the collection can go on, in local time."""
    now = datetime.now(timezone.utc)
    wait, reset = headers.get("retry-after", ""), headers.get("x-ratelimit-reset", "")
    until = now + timedelta(minutes=1)
    if wait.isdigit():
        until = now + timedelta(seconds=int(wait))
    elif reset.isdigit():
        until = max(until, datetime.fromtimestamp(int(reset), timezone.utc))
    return f"GitHub allows no more requests until {until.astimezone():%H:%M}."


def elsewhere():
    """A warning if the questions, and the token with them, are not sent to GitHub."""
    return "" if API == GITHUB else f"The token is sent to {API}, as asked by GPM_GITHUB_API, and not to GitHub."


class _NoRedirection(urllib.request.HTTPRedirectHandler):
    """A redirection would carry the token to an address that nobody checked."""

    def redirect_request(self, *_):
        return None


class Client:
    """Reads GitHub with a token, one request after the other as GitHub asks."""

    def __init__(self, token, pauses=RETRIES):
        self.pauses = pauses
        self.now = datetime.now(timezone.utc)  # then the clock of GitHub, after each answer
        self.scopes = None  # rights of the token, when GitHub tells them
        self.left = {}  # requests that are still allowed, for “core” (REST) and “graphql”
        self.answered = lambda: None  # called after each answer
        self._open = urllib.request.build_opener(_NoRedirection).open
        self._headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": f"GitHub-Project-Monitor/{VERSION}",
            "X-GitHub-Api-Version": API_VERSION,
        }

    def _ask(self, address, body=None):
        """The answer, as (data, headers). Asks again after a temporary failure."""
        for pause in (*self.pauses, None):
            try:
                return self._ask_once(address, body)
            except (Failed, Unreachable):
                if pause is None:
                    raise
                time.sleep(pause)

    def _ask_once(self, address, body):
        data = None if body is None else json.dumps(body).encode()
        try:
            with self._open(urllib.request.Request(address, data, self._headers), timeout=TIMEOUT) as answer:
                content, headers = answer.read(), _lower(answer.headers)
        except urllib.error.HTTPError as error:
            with error:
                raise problem(error.code, _lower(error.headers), _message(error)) from None
        except (OSError, http.client.HTTPException) as error:
            reason = getattr(error, "reason", None) or error
            raise Unreachable(f"GitHub could not be reached ({reason}).") from None
        self._listen(headers)
        self.answered()
        try:
            return (json.loads(content) if content else None), headers
        except ValueError:
            raise Failed("GitHub gave an answer that cannot be read.") from None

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
            raise RateLimited(_limit_text(headers))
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


def _message(error):
    try:
        return str(json.loads(error.read()).get("message", ""))
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return ""
