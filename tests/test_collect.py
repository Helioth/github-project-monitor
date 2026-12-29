"""Collections from an invented GitHub. The numbers F1, F2… are those of the defects of the old version."""

import contextlib
import errno
import fcntl
import io
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from datetime import timedelta
from unittest import mock

from fake_github import NO_RIGHT, FakeGitHub, issue, release, review, word
from helpers import ROOT, TestCase

from gpm import collect as collect_module
from gpm import command, config, figures, github, past, running, signin, words
from gpm.collect import NOT_YOURS, add_by_name, collect, look_at_account
from gpm.opening import open_history
from gpm.store import Store, expected

LIMIT = "GitHub allows no more requests until"


class Collections(TestCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        os.environ["GH_TOKEN"] = "invented"
        os.environ["GPM_GITHUB_API"] = self.fake.address
        self.replace(github, "API", self.fake.address)
        self.replace(github.Client.__init__, "__defaults__", ((0, 0),))  # no pause between the attempts
        self.replace(github.Pace, "LEAST", 0)  # as if more requests were allowed in a minute
        self.settings = config.load()

    def collect(self, clean=True):
        result = collect(self.settings)
        if clean:
            self.assertEqual((result.problem, result.failures), ("", []))
        return result

    def rows(self, query, *values):
        store = open_history()
        self.addCleanup(store.close)
        return [tuple(row) for row in store.rows(query, *values)]

    def traffic(self, name="octo/tool"):
        return {
            row[0]: row[1:]
            for row in self.rows(
                "SELECT day, views, visitors, clones, cloners FROM traffic JOIN repositories ON id = repository"
                " WHERE name = ? AND coalesce(views, 0) + coalesce(clones, 0) > 0",
                name,
            )
        }

    def attention(self):
        return [row[0] for row in self.rows("SELECT name || ' ' || kind FROM attention ORDER BY 1")]


class Refusals(Collections):
    """F1, F10: only an answer writes data, and the others say why."""

    def three(self):
        for number in range(3):
            name = f"octo/r{number}"
            self.fake.add(
                name,
                stars={"2026-01-01": 5},
                releases=[release("v1", "2026-02-01", 100, 50)],
                issues=[issue("alice", self.fake.ago(days=3), name=name)],
                views={self.fake.day(1): (10, 3)},
                clones={self.fake.day(1): (4, 2)},
            )
        self.collect()

    def counts(self):
        return self.rows("SELECT day, stars, downloads, issues FROM counts ORDER BY day, repository")

    def test_rate_limit_in_the_middle(self):
        """What was read is kept. Nothing else is asked, and what was not read does not become zero."""
        self.three()
        before, waiting = self.counts(), self.attention()
        self.assertEqual(before, [("2026-06-15", 5, 150, 1)] * 3)
        self.assertEqual(len(waiting), 3)
        self.fake.advance(days=1)
        for number in range(3):
            self.fake.repositories[f"octo/r{number}"]["views"][self.fake.day(1)] = (20, 6)
        self.fake.requests.clear()
        self.fake.held = self.until_the_first_one_is_read
        result = self.collect(clean=False)
        self.assertTrue(result.problem.startswith(LIMIT), result.problem)
        self.assertEqual((result.followed, result.collected), (3, 1))
        self.assertEqual(self.counts()[:3], before)
        self.assertNotIn(0, [value for row in self.counts() for value in row])
        self.assertEqual(self.attention(), waiting)
        known = {"2026-06-14": (10, 3, 4, 2)}
        self.assertEqual(self.traffic("octo/r2"), known)
        self.assertEqual(self.traffic("octo/r0"), {**known, "2026-06-15": (20, 6, 0, 0)})
        asked = [name for name in self.fake.requests if "/r1/" in name or "/r2/" in name]
        self.assertEqual(sorted(asked), [f"/repos/octo/r{number}/traffic/views" for number in (1, 2)])

    def until_the_first_one_is_read(self, name):
        """The two others wait for it, then GitHub refuses them."""
        last = "/repos/octo/r0/releases"
        if name == last:  # once the others have asked
            return sum(asked.endswith(("/r1/traffic/views", "/r2/traffic/views")) for asked in self.fake.requests) < 2
        if "/r0/" in name or "traffic" not in name:
            return False
        if last not in self.fake.requests or last in self.fake.busy:
            return True
        self.fake.limit_after = 0
        return False

    def test_rate_limit_from_the_first_request(self):
        self.three()
        before = self.counts()
        self.fake.requests.clear()
        self.fake.limit_after = 0
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(command.main(["--once"]), 1)
        self.assertIn(LIMIT, errors.getvalue())
        self.assertEqual(self.counts(), before)
        run = self.rows("SELECT followed, collected, problem FROM runs ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(run[:2], (0, 0))
        self.assertIn(LIMIT, run[2])

    def test_secondary_limit(self):
        for refusal in (403, {}, "You have exceeded a secondary rate limit"), (429, {"retry-after": "60"}, ""):
            reason = github.problem(*refusal)
            self.assertIsInstance(reason, github.RateLimited)
            self.assertTrue(str(reason).startswith(github.TOO_FAST), reason)
        self.assertTrue(str(github.problem(403, {"x-ratelimit-remaining": "0"}, "")).startswith(LIMIT))

    def test_one_kind_of_data_fails(self):
        self.three()
        self.fake.advance(days=1)
        self.fake.failures = {"octo/r1/releases": (502, "Bad gateway")}
        result = self.collect(clean=False)
        self.assertEqual([failure[:2] for failure in result.failures], [("octo/r1", "releases")])
        self.assertEqual(self.fake.requests.count("/repos/octo/r1/releases"), 4, "asked again twice")
        self.assertEqual(
            self.counts()[3:], [("2026-06-16", 5, 150, 1), ("2026-06-16", 5, None, 1), ("2026-06-16", 5, 150, 1)]
        )

    def test_a_field_that_is_not_permitted_is_unknown(self):
        self.fake.add("octo/tool", forbidden=["issues", "defaultBranchRef"])
        result = self.collect(clean=False)
        self.assertEqual([failure[1] for failure in result.failures], ["issues", "tests of the branch"])
        self.assertEqual(self.rows("SELECT issues, pulls, watchers FROM counts"), [(None, 0, 1)])

    def test_one_repository_that_breaks_the_question_does_not_deprive_the_others(self):
        self.three()
        answer = self.fake.graphql_details

        def details(errors, ids):
            if f"R_{self.fake.repositories['octo/r1']['id']}" in ids:
                raise ValueError("the invented GitHub breaks")
            return answer(errors, ids)

        self.fake.graphql_details = details
        self.replace(self.fake, "graphql", self.breaking(self.fake.graphql))
        result = self.collect(clean=False)
        self.assertEqual(result.collected, 2)
        self.assertEqual([failure[:2] for failure in result.failures], [("octo/r1", "everything")])

    @staticmethod
    def breaking(graphql):
        def answer(name, variables):
            try:
                return graphql(name, variables)
            except ValueError:
                return 502, {"message": "Bad gateway"}, {}

        return answer

    def test_a_refusal_inside_a_list_is_not_an_absence(self):  # G12
        self.three()
        self.fake.refused = {"octo/r1"}
        result = self.collect(clean=False)
        self.assertEqual({failure[1] for failure in result.failures}, {"repositories", "everything"})
        self.assertIn("GitHub does not allow it: Sign on", result.failures[0][2])
        self.assertEqual(self.rows("SELECT count(gone) FROM repositories"), [(0,)])
        self.assertEqual(result.collected, 2)

    def test_the_failures_of_this_computer_are_recorded(self):  # G8
        self.fake.add("octo/tool")
        self.replace(Store, "save_counts", mock.Mock(side_effect=sqlite3.OperationalError("database or disk is full")))
        with self.assertRaises(sqlite3.OperationalError):
            self.collect()
        run = self.rows("SELECT collected, problem FROM runs")[0]
        self.assertEqual(run, (0, "The program failed: database or disk is full."))

    def test_an_answer_out_of_its_domain_is_a_failure(self):
        self.fake.add("octo/tool", watchers="many")
        self.fake.add("octo/other")
        result = self.collect(clean=False)
        self.assertEqual(result.collected, 1)
        self.assertIn("unexpected answer", result.failures[0][2])
        self.assertEqual(self.rows("SELECT count(*) FROM counts"), [(1,)])

    def test_no_answer_at_all_is_not_an_absence(self):
        self.three()
        self.fake.failures = {"details": (404, "Not Found")}
        self.assertEqual(len(self.collect(clean=False).failures), 3)
        self.assertEqual(self.rows("SELECT count(gone) FROM repositories"), [(0,)])

    def test_everything_fails(self):
        self.three()
        self.fake.failures = {"details": (500, "Server error")}
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(command.main(["--once", "--no-notification"]), 1)
        self.assertIn("octo/r0, everything: GitHub answered with an error (500).", errors.getvalue())

    def test_no_network(self):
        self.replace(github, "API", "http://127.0.0.1:9")
        result = self.collect(clean=False)
        self.assertIn("GitHub could not be reached", result.problem)

    def test_not_signed_in(self):
        del os.environ["GH_TOKEN"]
        result = self.collect(clean=False)
        self.assertIn("not signed in", result.problem)
        self.fake.failures = {".": (401, "Bad credentials")}
        os.environ["GH_TOKEN"] = "expired"
        self.assertIn("refused the sign-in", self.collect(clean=False).problem)

    def test_empty_repository_and_deleted_authors(self):
        self.fake.add("octo/empty", empty=True)
        self.fake.add("octo/ghost", issues=[issue(None, self.fake.ago(days=1), [word(None, self.fake.ago(hours=1))])])
        self.collect()
        self.assertEqual(self.rows("SELECT count(*) FROM counts"), [(2,)])
        self.assertEqual(self.rows("SELECT DISTINCT actor FROM events"), [("a deleted account",)])

    def test_traffic_of_others(self):
        self.fake.add("octo/tool", permission="READ", views={self.fake.day(1): (9, 9)})
        self.collect()
        self.assertEqual(self.rows("SELECT no_traffic FROM repositories"), [(NOT_YOURS,)])
        self.assertFalse(any("traffic" in request for request in self.fake.requests))

    def test_the_token_is_never_shown(self):
        os.environ["GH_TOKEN"] = "ghp_secret"
        self.fake.failures = {".": (500, "Server error")}
        with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(output):
            command.main(["--once"])
        written = b"".join(path.read_bytes() for path in self.folder.rglob("*") if path.is_file())
        self.assertNotIn(b"ghp_secret", written + output.getvalue().encode())


class Rights(Collections):
    """J1: what the token may not read of your own repositories is said, with what to do. It is not a normal state."""

    ADMINISTRATION = (
        "GitHub does not allow it: Resource not accessible by personal access token. Give the token access to the"
        " repository, with the right to read “Administration”, or sign in with “gh auth login”."
    )

    def setUp(self):
        super().setUp()
        self.sign_in("GitHub CLI")

    def sign_in(self, origin):
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "FAKE_GH"):
            os.environ.pop(name, None)
        name = {"GitHub CLI": "FAKE_GH", "the desktop keyring": ""}.get(origin, origin.split()[-1])
        if name:
            os.environ[name] = "invented"
        self.replace(signin, "from_keyring", lambda: "" if name else "invented")

    def days(self, number):
        """One collection a day; there were visitors every day. Returns the failures of the last one."""
        for _ in range(number):
            self.fake.advance(days=1)
            for repository in self.fake.repositories.values():
                repository["views"][self.fake.day(1)] = repository["clones"][self.fake.day(1)] = (10, 3)
            found = self.collect(clean=False)
            self.assertEqual(found.problem, "")
        return found.failures

    def refusals(self):
        return dict(self.rows("SELECT name, no_traffic FROM repositories"))

    def test_traffic_known_then_refused_then_given_again(self):
        self.fake.add("octo/tool")
        self.assertEqual(self.days(5), [])
        known = self.traffic()
        self.fake.failures = {"/traffic/": NO_RIGHT}
        self.assertEqual(self.days(20), [("octo/tool", "traffic", self.ADMINISTRATION)])
        self.assertEqual(self.traffic(), known)
        self.assertEqual(self.refusals(), {"octo/tool": self.ADMINISTRATION})
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            command.main(["--status"])
        self.assertIn(f"\nNot read: octo/tool, traffic: {self.ADMINISTRATION}\n", said.getvalue())
        self.assertEqual([tuple(row) for row in self.rows("SELECT what FROM failures")], [("traffic",)] * 20)
        self.fake.failures = {}
        self.assertEqual(self.days(1), [])
        self.assertEqual(self.refusals(), {"octo/tool": ""})
        last = {self.fake.day(number) for number in range(1, 15)}  # what GitHub still has
        self.assertEqual(set(self.traffic()), {*known, *last})

    def test_refused_from_the_first_day_in_one_repository_among_several(self):
        for name in ("octo/one", "octo/two"):
            self.fake.add(name)
        self.fake.add("octo/library", permission="READ")  # that of someone else: this is normal
        self.fake.failures = {"octo/one/traffic": NO_RIGHT}
        self.assertEqual(self.days(1), [("octo/one", "traffic", self.ADMINISTRATION)])
        self.assertEqual(self.fake.requests.count("/repos/octo/one/traffic/clones"), 0, "it would be the same answer")
        self.assertEqual(self.refusals(), {"octo/library": NOT_YOURS, "octo/one": self.ADMINISTRATION, "octo/two": ""})
        self.assertEqual(len(self.traffic("octo/two")), 1)

    def test_the_rights_of_a_classic_token(self):
        self.fake.add("octo/tool")
        self.fake.failures = {"/traffic/": (403, "Must have push access to repository.")}
        said = "GitHub does not allow it: Must have push access to repository."
        for scopes, advice in (("read:org", " To allow it: gh auth refresh --scopes repo"), ("repo, read:org", "")):
            self.fake.scopes = scopes
            self.assertEqual(self.days(1), [("octo/tool", "traffic", said + advice)])

    def test_what_to_do_depends_on_where_the_sign_in_comes_from(self):  # K1
        """GitHub CLI changes its own token only, and does nothing as long as there is a variable."""
        self.fake.add("octo/tool")
        self.fake.failures = {"/traffic/": NO_RIGHT}
        login, both = "sign in with “gh auth login”", "a token with the rights “repo” and “read:org”"
        keyring = f"To allow it, {login}, or remove this token in Preferences › Account and paste {both}."
        for origin, to_allow, otherwise, refused in (
            ("GitHub CLI", "To allow it: gh auth refresh --scopes {}", login, "Sign in again."),
            ("the desktop keyring", keyring, login, "Sign in again."),
            *(
                (
                    f"the variable {name}",
                    f"To allow it, put {both} in the variable {name}, or remove the variable {name}, then {login}.",
                    f"remove the variable {name}, then {login}",
                    f"Put another token in the variable {name}, or remove it:"
                    " nothing else is used as long as it is there.",
                )
                for name in ("GH_TOKEN", "GITHUB_TOKEN")
            ),
        ):
            with self.subTest(origin):
                self.sign_in(origin)
                self.fake.scopes = "public_repo"
                self.assertTrue(self.days(1)[0][2].endswith(f" access token. {to_allow.format('repo')}"))
                account = look_at_account(self.settings)
                missing = "Private repositories cannot be read with this sign-in. "
                self.assertEqual((account.origin, account.missing), (origin, missing + to_allow.format("repo")))
                self.fake.scopes = "read:org"
                account = look_at_account(self.settings)
                self.assertIn("The traffic of the repositories cannot be read with this sign-in.", account.missing)
                self.assertEqual(account.problem, "", "what to do is said once")
                self.fake.scopes = "repo"
                missing = "Your organisations cannot be listed with this sign-in. "
                self.assertEqual(look_at_account(self.settings).missing, missing + to_allow.format("read:org"))
                self.fake.scopes = None
                self.assertTrue(
                    self.days(1)[0][2].endswith(f"with the right to read “Administration”, or {otherwise}.")
                )
                failures, self.fake.failures = self.fake.failures, {".": (401, "Bad credentials")}
                self.assertEqual(
                    look_at_account(self.settings).problem,
                    f"GitHub refused the sign-in that comes from {origin}. {refused}",
                )
                self.fake.failures = failures

    def test_what_the_plan_does_not_include_is_not_a_failure(self):
        """It would be the same every day, and no right of the token changes it."""
        self.fake.add("octo/tool")
        self.assertEqual(self.days(1), [])
        self.fake.failures = {"/traffic/": (403, "Upgrade to GitHub Pro or make this repository public.")}
        reason = f"{words.NOT_IN_PLAN}: Upgrade to GitHub Pro or make this repository public."
        self.assertEqual((self.days(3), self.refusals()), ([], {"octo/tool": reason}))
        self.assertEqual(look_at_account(self.settings).problem, "")

    def test_a_refusal_without_a_word(self):
        self.fake.add("octo/tool")
        self.fake.failures = {"/traffic/": (403, "")}
        said = self.ADMINISTRATION.replace(": Resource not accessible by personal access token", "")
        self.assertEqual(self.days(1), [("octo/tool", "traffic", said)])

    def test_each_other_kind_of_data(self):
        repository = self.fake.add(
            "octo/tool", tests="FAILURE", releases=[release("v1", "2026-02-01", 100)], stars={"2026-01-01": 5},
            issues=[issue("alice", self.fake.ago(days=3))], pulls=[issue("bob", self.fake.ago(days=2))],
        )  # fmt: skip
        self.assertEqual(self.days(1), [])
        waiting, everything = self.attention(), [(1, 1, 5, 100)]
        self.assertEqual(waiting, ["octo/tool failed", "octo/tool waiting", "octo/tool waiting"])
        cases = (
            ("releases", ["releases"], {}, "Contents", (1, 1, 5, None)),
            ("releases", [], {"/releases": NO_RIGHT}, "Contents", (1, 1, 5, None)),
            ("issues", ["issues", "everyIssue", "lastIssue"], {"^issues": NO_RIGHT}, "Issues", (None, 1, 5, 100)),
            (
                "pull requests", ["pullRequests", "everyPull", "lastPull"], {"^pulls": NO_RIGHT}, "Pull requests",
                (1, None, 5, 100),
            ),
            ("tests of the branch", ["defaultBranchRef"], {}, "Commit statuses", (1, 1, 5, 100)),
        )  # fmt: skip
        for what, parts, failures, right, counted in cases:
            with self.subTest(what, parts=parts):
                repository["forbidden"], self.fake.failures = parts, failures
                found = self.days(1)
                self.assertEqual([failure[:2] for failure in found], [("octo/tool", what)], "said once")
                self.assertIn(f"with the right to read “{right}”", found[0][2])
                self.assertEqual("GitHub Actions" in found[0][2], what == "tests of the branch")
                everything.append(counted)
                self.assertEqual(self.rows("SELECT issues, pulls, stars, downloads FROM counts"), everything)
                self.assertEqual(self.attention(), waiting, "nothing that is known is lost")
        repository["forbidden"], self.fake.failures = ["viewerPermission"], {}
        self.assertEqual([failure[1] for failure in self.days(1)], ["some details"])
        self.assertEqual((self.refusals(), self.attention()), ({"octo/tool": ""}, waiting), "it is still yours")
        repository["forbidden"], self.fake.failures = [], {"presence": NO_RIGHT, "search": NO_RIGHT}
        repository["issues"].clear()
        found = [failure[:2] for failure in self.days(1)]
        self.assertEqual(
            found,
            [("GitHub", "requests for your review"), ("GitHub", "what is assigned to you"),
             ("octo/tool", "what waits for an answer")],
        )  # fmt: skip
        self.assertEqual(self.attention(), waiting)

    def test_the_past(self):
        self.fake.add("octo/tool", stars={"2026-01-01": 5}, issues=[issue("alice", self.fake.ago(days=3))])
        self.fake.failures = {"stargazers|^issues$": NO_RIGHT}
        found = [failure[1] for failure in self.collect(clean=False).failures]
        self.assertEqual(found, ["past of the issues", "past of the stars"])

    def test_organisations_that_cannot_be_listed(self):
        """Those that are followed are read all the same, and the preferences say it."""
        self.fake.organisations["team"] = []
        self.fake.add("team/one")
        self.settings["accounts"] = {"team": True, "guild": False}
        self.collect()
        self.fake.add("team/two")

        def part(errors):
            errors.append({"type": "FORBIDDEN", "path": ["viewer", "organizations"], "message": NO_RIGHT[1]})
            return {"viewer": {"login": "octo", "organizations": None}}

        for refuse in (
            lambda: self.replace(self.fake, "graphql_viewer", part),
            lambda: self.fake.failures.update({"^viewer$": NO_RIGHT}),  # the whole question, for a classic token
        ):
            refuse()
            self.assertEqual(self.collect().collected, 2)
            account = look_at_account(self.settings)
            self.assertEqual((account.login, account.organisations, account.problem), ("octo", ["team"], ""))
            self.assertIn("Your organisations cannot be listed with this sign-in. GitHub does not", account.missing)

    def test_an_organisation_that_refuses_a_whole_repository(self):
        """GitHub tells what to do. Its traffic is being lost too."""
        self.fake.add("octo/tool")
        self.assertEqual(self.days(1), [])
        self.fake.refused = {"octo/tool"}
        self.assertIn(("octo/tool", "everything", "GitHub does not allow it: Sign on."), self.days(1))
        self.assertEqual(self.refusals(), {"octo/tool": "GitHub does not allow it: Sign on."})
        self.fake.refused = set()
        self.fake.failures = {"/traffic/": (403, "Resource protected by organization SAML enforcement. Grant it.")}
        said = "GitHub does not allow it: Resource protected by organization SAML enforcement. Grant it."
        self.assertEqual(self.days(1), [("octo/tool", "traffic", said)])

    def test_the_preferences_try_it(self):
        """Before the first collection too, and with the sign-in of now, not with that of the last collection."""
        for name in ("octo/one", "octo/two"):
            self.fake.add(name)
        self.fake.failures = {"octo/one/traffic": NO_RIGHT}
        said = f"octo/one, traffic: {self.ADMINISTRATION}"
        self.assertEqual(look_at_account(self.settings).problem, said)
        self.fake.failures = {"octo/two/traffic": NO_RIGHT}
        self.assertEqual(look_at_account(self.settings).problem, "", "the first one is tried")
        self.collect(clean=False)
        self.assertEqual(look_at_account(self.settings).problem, said.replace("one", "two"), "that which was refused")
        self.fake.failures = {}
        self.assertEqual(look_at_account(self.settings).problem, "")
        self.fake.failures = {"/traffic/": (429, "You have exceeded a secondary rate limit")}
        account = look_at_account(self.settings)
        self.assertEqual((account.login, account.problem), ("octo", ""), "you are signed in all the same")


class Traffic(Collections):
    """F2, F4: each day keeps its best value, and only the days that GitHub knows are stored."""

    def test_a_good_value_is_never_replaced_by_a_smaller_one(self):
        day = self.fake.day(3)
        tool = self.fake.add("octo/tool", views={day: (10, 3)}, clones={day: (4, 2), self.fake.day(2): (7, 5)})
        self.collect()
        self.assertEqual(self.traffic(), {day: (10, 3, 4, 2), self.fake.day(2): (0, 0, 7, 5)})
        tool["views"], tool["clones"] = {day: (2, 1)}, {"missing": {day}}
        self.collect()
        self.assertEqual(self.traffic()[day], (10, 3, 4, 2))
        tool["views"] = {day: (12, 4)}
        self.collect()
        self.assertEqual(self.traffic()[day], (12, 4, 4, 2))

    def test_views_and_clones_are_independent(self):
        day = self.fake.day(1)
        self.fake.add("octo/tool", views={day: (10, 3)}, clones={day: (4, 2)})
        self.fake.failures = {"traffic/clones": (502, "Bad gateway")}
        self.collect(clean=False)
        self.assertEqual(self.traffic(), {day: (10, 3, None, None)})
        self.fake.failures = {"traffic/views": (502, "Bad gateway")}
        self.collect(clean=False)
        self.assertEqual(self.traffic(), {day: (10, 3, 4, 2)})

    def test_days_before_the_creation_are_not_stored(self):
        self.fake.add("octo/tool", created=self.fake.day(3))
        self.collect()
        days = [row[0] for row in self.rows("SELECT day FROM traffic ORDER BY day")]
        self.assertEqual(days, [self.fake.day(3), self.fake.day(2), self.fake.day(1)])

    def test_the_command_tells_what_is_known(self):
        self.fake.add("octo/new", created=self.fake.day(1), views={self.fake.day(1): (5, 2)})
        self.fake.add("octo/tool", clones={self.fake.day(2): (1, 1)})
        self.collect()
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            command.main(["--status"])
        first, last = self.fake.day(14), self.fake.day(1)
        self.assertIn(f"\nocto/new: 1 day ({last}), 5 views, 0 clones\n", said.getvalue())
        self.assertIn(f"\nocto/tool: 14 days ({first} to {last}), 0 views, 1 clone\n", said.getvalue())

    def test_a_missing_day_stays_unknown(self):
        self.fake.add("octo/tool", views={"missing": {self.fake.day(2)}}, clones={"missing": {self.fake.day(2)}})
        self.collect()
        self.assertEqual(self.rows("SELECT count(*) FROM traffic WHERE day = ?", self.fake.day(2)), [(0,)])
        self.assertEqual(self.rows("SELECT count(*) FROM traffic"), [(13,)])

    def test_long_history_grows_day_after_day(self):
        tool = self.fake.add("octo/tool")
        expected = {}
        for _ in range(4):
            for number in range(1, 15):
                day = self.fake.day(number)
                expected[day] = tool["views"][day] = (int(day[-2:]), 1)
            self.collect()
            self.fake.advance(days=10)
        self.assertEqual({day: value[:2] for day, value in self.traffic().items()}, expected)
        self.assertEqual(len(expected), 44)

    def test_different_visitors_and_origins(self):
        referrers = [{"referrer": "news.example", "count": 9, "uniques": 7}]
        paths = [{"path": "/octo/tool", "title": "Tool", "count": 5, "uniques": 4}]
        tool = self.fake.add("octo/tool", views={"different": 32}, referrers=referrers, paths=paths)
        self.collect()
        self.fake.advance(days=1)
        self.collect()
        self.assertEqual(self.rows("SELECT visitors, cloners FROM windows"), [(32, 0)] * 2)
        self.assertEqual(self.rows("SELECT count(*) FROM sources"), [(2,)], "stored again without a change")
        tool["referrers"] = [*referrers, {"referrer": "search.example", "count": 1, "uniques": 1}]
        self.fake.advance(days=1)
        self.collect()
        store = open_history()
        self.addCleanup(store.close)
        found = [(row["name"], row["since"]) for row in store.sources(1, "referrer")]
        self.assertEqual(found, [("news.example", "2026-06-15"), ("search.example", "2026-06-17")])

    def test_nobody_came_is_an_answer(self):  # G4
        tool = self.fake.add("octo/tool", referrers=[{"referrer": "news.example", "count": 9, "uniques": 7}])
        self.collect()
        tool["referrers"] = []
        for _ in range(2):
            self.fake.advance(days=1)
            self.collect()
        store = open_history()
        self.addCleanup(store.close)
        self.assertEqual(store.sources(1, "referrer"), [])
        self.assertEqual(store.sources_read(1, "referrer"), "2026-06-17")
        self.assertEqual(self.rows("SELECT count(*) FROM sources WHERE kind = 'referrer'"), [(2,)])


class Activity(Collections):
    """F6: nothing that happened is lost."""

    def titles(self):
        return sorted(
            row[0]
            for row in self.rows(
                "SELECT name || ' ' || kind || ' ' || title FROM events JOIN repositories ON id = repository"
            )
        )

    def test_events_of_a_repository_that_failed_come_at_the_next_collection(self):
        one, two = self.fake.add("octo/one"), self.fake.add("octo/two")
        self.collect()
        self.fake.advance(hours=24)
        for name, repository in (("octo/one", one), ("octo/two", two)):
            repository["issues"].append(
                issue("alice", self.fake.ago(hours=1), [word("bob", self.fake.ago(hours=1))], name=name)
            )
        self.fake.failures = {"details": (502, "Bad gateway")}
        self.collect(clean=False)
        self.assertEqual(self.titles(), [])
        self.fake.failures = {}
        self.fake.advance(hours=24)
        self.collect()
        expected = [f"octo/{name} {kind} It crashes" for name in ("one", "two") for kind in ("comment", "issue")]
        self.assertEqual(self.titles(), expected)

    def test_opened_and_closed_between_two_collections(self):
        tool = self.fake.add("octo/tool")
        self.collect()
        self.fake.advance(days=1)
        tool["issues"].append(issue("alice", self.fake.ago(hours=5), title="Short", closed=self.fake.ago(hours=4)))
        self.collect()
        self.assertEqual(self.titles(), ["octo/tool issue Short"])

    def test_more_than_a_hundred_comments_and_issues(self):
        comments = [word("alice", self.fake.ago(minutes=500 - n)) for n in range(230)]
        issues = [issue("bob", self.fake.ago(days=2, minutes=n)) for n in range(120)]
        self.fake.add("octo/tool", issues=[issue("alice", self.fake.ago(days=1), comments), *issues])
        self.collect()
        kinds = dict(self.rows("SELECT kind, count(*) FROM events GROUP BY kind"))
        self.assertEqual(kinds, {"comment": 230, "issue": 121})

    def test_reviews_and_remarks_on_the_code(self):
        remark = word("alice", self.fake.ago(hours=2))
        reviews = [
            review("alice", self.fake.ago(hours=2), remarks=[remark]),
            review("bob", self.fake.ago(hours=1), "Fine"),
        ]
        pull = issue("octo", self.fake.ago(hours=3), title="Faster", reviews=reviews, association="OWNER")
        self.fake.add("octo/tool", pulls=[pull])
        self.collect()
        self.assertEqual(self.titles(), ["octo/tool comment Faster", "octo/tool review Faster"])
        self.assertEqual(self.rows("SELECT actor, title FROM attention"), [("bob", "reviewed “Faster”")])

    def test_more_than_thirty_reviews_and_remarks(self):
        remarks = [word("alice", self.fake.ago(hours=5)) for _ in range(75)]
        reviews = [review("alice", self.fake.ago(hours=5), "Look", remarks)]
        reviews += [review("bob", self.fake.ago(minutes=200 - n), "Fine") for n in range(70)]
        self.fake.add("octo/tool", pulls=[issue("octo", self.fake.ago(days=1), reviews=reviews, association="OWNER")])
        self.collect()
        kinds = dict(self.rows("SELECT kind, count(*) FROM events GROUP BY kind"))
        self.assertEqual(kinds, {"comment": 75, "review": 71})

    def test_what_was_refused_is_asked_again(self):
        first, second = (issue("alice", self.fake.ago(days=1), title=title) for title in ("One", "Two"))
        self.fake.add("octo/tool", issues=[first, second])
        answer = self.fake.graphql_issues_activity

        def partial(errors, **variables):
            data = answer(errors, **variables)
            data["node"]["issues"]["nodes"][0] = None
            errors.append({"type": "FORBIDDEN", "path": ["node", "issues", "nodes", 0], "message": "Sign on"})
            return data

        self.fake.graphql_issues_activity = partial
        self.assertEqual([failure[1] for failure in self.collect(clean=False).failures], ["part of the issues"])
        self.assertEqual(len(self.titles()), 1)
        self.fake.graphql_issues_activity = answer
        self.collect()
        self.assertEqual(len(self.titles()), 2)

    def test_quiet_repositories_are_not_asked_again(self):
        self.fake.add("octo/tool", issues=[issue("alice", self.fake.ago(days=5))])
        self.collect()
        self.assertIn("issues_activity", self.fake.requests)
        self.fake.advance(days=1)
        self.fake.requests.clear()
        self.collect()
        self.assertNotIn("issues_activity", self.fake.requests)


class Attention(Collections):
    def test_waiting_for_an_answer(self):
        ago = self.fake.ago
        answered = [word("alice", ago(days=2)), word("octo", ago(days=1), "OWNER")]
        self.fake.add(
            "octo/tool",
            issues=[
                issue("alice", ago(days=4), title="No answer"),
                issue("alice", ago(days=4), answered, title="Answered"),
                issue("octo", ago(days=4), [word("bob", ago(days=1))], title="Mine", association="OWNER"),
                issue("robot[bot]", ago(days=4), title="Automatic"),
                issue("alice", ago(days=4), title="Closed", closed=ago(days=3)),
                issue("alice", ago(days=4), [word("alice", ago(days=2))], title="Again", closed=ago(days=3)),
                issue("alice", ago(days=4), [word("carol", ago(days=1), "MEMBER")], title="Answered by another"),
            ],
        )
        self.collect()
        found = {row[0] for row in self.rows("SELECT actor || ' ' || title FROM attention")}
        self.assertEqual(found, {"alice opened “No answer”", "bob commented on “Mine”", "alice commented on “Again”"})

    def test_answering_removes_it_and_done_hides_it_until_something_new(self):
        first, second = (issue("alice", self.fake.ago(days=2), title=title) for title in ("One", "Two"))
        self.fake.add("octo/tool", issues=[first, second])
        self.collect()
        store = open_history()
        self.addCleanup(store.close)
        self.assertEqual(len(store.attention()), 2)
        store.mark("done", [item for item in store.attention() if "Two" in item["title"]])
        self.assertEqual([item["title"] for item in store.attention()], ["opened “One”"])
        self.fake.advance(days=1)
        for item, author, association in ((first, "octo", "OWNER"), (second, "alice", "NONE")):
            item["comments"].append(word(author, self.fake.ago(hours=1), association))
            item["updatedAt"] = self.fake.ago(hours=1)
        self.collect()
        self.assertEqual([item["title"] for item in store.attention()], ["commented on “Two”"])

    def test_requests_from_all_of_github(self):
        self.fake.add("octo/tool")
        asked = issue("alice", self.fake.ago(days=1), title="Please look", name="others/library")
        self.fake.asked["review"] = [asked]
        self.fake.asked["assigned"] = [issue("bob", self.fake.ago(days=1)) for _ in range(60)]
        self.collect()
        self.assertEqual(len(self.attention()), 61)
        self.fake.asked = {"review": [asked], "assigned": []}
        self.fake.failures = {"search": (502, "Bad gateway")}
        self.collect(clean=False)
        self.assertEqual(len(self.attention()), 61, "a refusal emptied the list")
        self.fake.failures = {}
        self.collect()
        self.assertEqual(self.attention(), ["others/library review"])

    def test_what_does_not_exist_any_more_does_not_wait(self):  # G11
        ago = self.fake.ago
        issues = [issue("alice", ago(days=2), title=title) for title in ("Stays", "Deleted", "Transferred")]
        tool = self.fake.add("octo/tool", issues=issues, tests="FAILURE")
        self.collect()
        self.assertEqual(len(self.attention()), 4)
        issues[2]["url"] = f"https://github.com/octo/other/issues/{issues[2]['number'] + 1000}"
        del tool["issues"][1]
        self.fake.advance(days=1)
        self.fake.failures = {"presence": (502, "Bad gateway")}
        self.collect(clean=False)
        self.assertEqual(len(self.attention()), 4, "a refusal is not an absence")
        self.fake.failures = {}
        self.collect()
        found = [row[0] for row in self.rows("SELECT title FROM attention WHERE kind = 'waiting'")]
        self.assertEqual(found, ["opened “Stays”"])
        tool["permission"] = "READ"
        self.collect()
        self.assertEqual(self.attention(), [], "nobody expects an answer from you any more")

    def test_nothing_waits_in_a_repository_that_was_deleted(self):
        self.fake.add("octo/tool", tests="FAILURE", issues=[issue("alice", self.fake.ago(days=2))])
        self.fake.add("octo/other")
        self.collect()
        self.assertEqual(len(self.attention()), 2)
        del self.fake.repositories["octo/tool"]
        self.collect()
        self.assertEqual(self.attention(), [])

    def test_failed_tests(self):
        tool = self.fake.add("octo/tool", tests="FAILURE", commit="abc")
        self.collect()
        self.assertEqual(self.attention(), ["octo/tool failed"])
        tool["forbidden"] = ["defaultBranchRef"]
        self.collect(clean=False)
        self.assertEqual(self.attention(), ["octo/tool failed"])
        tool.update(forbidden=[], tests="SUCCESS")
        self.collect()
        self.assertEqual(self.attention(), [])


class Counters(Collections):
    def test_beyond_a_hundred(self):  # F7
        issues = [issue("alice", "2026-01-01T00:00:00Z") for _ in range(250)]
        pulls = [issue("alice", "2026-01-01T00:00:00Z") for _ in range(120)]
        releases = [release(f"v{n}", "2026-01-01", 1) for n in range(150)]
        self.fake.add("octo/tool", issues=issues, pulls=pulls, releases=releases)
        self.collect()
        self.assertEqual(self.rows("SELECT issues, pulls, downloads FROM counts"), [(250, 120, 150)])

    def test_watchers(self):  # F8
        self.fake.add("octo/tool", watchers=3)
        self.collect()
        self.assertEqual(self.rows("SELECT watchers FROM counts"), [(3,)])

    def test_downloads_do_not_fall_when_a_file_is_deleted(self):  # F27
        tool = self.fake.add("octo/tool", releases=[release("v2", "2026-02-01", 41), release("v1", "2026-01-01", 499)])
        self.collect()
        del tool["releases"][1]
        self.fake.advance(days=1)
        self.collect()
        self.assertEqual(self.rows("SELECT downloads FROM counts ORDER BY day"), [(540,), (540,)])
        tool["releases"][0]["assets"][0]["download_count"] = 50
        self.fake.advance(days=1)
        self.collect()
        tool["releases"].clear()
        self.fake.advance(days=1)
        self.collect()
        self.assertEqual(self.rows("SELECT downloads FROM counts ORDER BY day"), [(540,), (540,), (549,), (549,)])
        self.assertEqual(self.rows("SELECT count(*) FROM assets"), [(3,)], "stored again without a change")

    def test_the_past_is_recovered(self):
        self.fake.add(
            "octo/tool",
            created="2025-01-01",
            stars={"2025-01-05": 2, "2025-03-01": 1},
            forks=["2025-02-01", "2025-02-01"],
            issues=[issue("alice", "2025-01-10T00:00:00Z", closed="2025-01-20T00:00:00Z")],
        )
        self.collect()
        found = self.rows("SELECT kind, day, number FROM past WHERE number ORDER BY kind, day")
        self.assertEqual(
            found,
            [("forks", "2025-02-01", 2), ("issues", "2025-01-10", 1), ("issues closed", "2025-01-20", 1),
             ("stars", "2025-01-05", 2), ("stars", "2025-03-01", 1)],
        )  # fmt: skip
        self.assertEqual(self.recovered(), dict.fromkeys(("forks", "issues", "pulls", "stars"), "2026-06-15"))
        self.fake.requests.clear()
        self.fake.advance(days=1)
        self.collect()
        self.assertNotIn("forks", self.fake.requests, "read again although no day is missing")
        self.fake.advance(days=5)
        self.collect()
        self.assertIn("forks", self.fake.requests, "days without collection were not recovered")

    def recovered(self):
        return dict(self.rows("SELECT kind, until FROM recovered"))

    def test_a_past_that_was_not_read_is_asked_again_until_it_is(self):  # G7
        self.fake.add("octo/tool", stars={"2025-01-05": 2}, forks=["2025-02-01"])
        self.fake.failures = {"^forks$": (502, "Bad gateway")}
        for _ in range(3):
            self.assertEqual([failure[1] for failure in self.collect(clean=False).failures], ["past of the forks"])
            self.fake.advance(days=1)
        self.assertEqual(sorted(self.recovered()), ["issues", "pulls", "stars"], "one kind does not lose the others")
        self.fake.failures = {}
        self.collect()
        self.assertEqual(sorted(self.recovered()), ["forks", "issues", "pulls", "stars"])

    def test_the_days_without_collection_are_recovered_even_after_a_failure(self):  # G7
        tool = self.fake.add("octo/tool", stars={"2025-01-05": 2})
        self.collect()
        self.fake.advance(days=14)
        tool["stars"][self.fake.day(7)] = 3
        self.fake.failures = {"stargazers/history": (502, "Bad gateway")}
        self.collect(clean=False)
        self.fake.failures = {}
        self.fake.advance(days=1)
        self.collect()
        self.assertEqual(self.rows("SELECT number FROM past WHERE day = ?", self.fake.day(8)), [(3,)])

    def test_after_an_absence_only_what_is_missing_is_read(self):
        closed = issue("alice", "2025-01-02T00:00:00Z")
        old = [issue("alice", "2025-01-03T00:00:00Z") for _ in range(250)]
        tool = self.fake.add("octo/tool", issues=[closed, *old], forks=["2025-02-01"] * 250)
        self.collect()
        self.assertEqual((self.fake.requests.count("issues"), self.fake.requests.count("forks")), (3, 3))
        self.fake.advance(days=10)
        closed.update(closedAt=self.fake.ago(days=5), updatedAt=self.fake.ago(days=5))
        tool["issues"].append(issue("bob", self.fake.ago(days=4)))
        tool["forks"].append(self.fake.day(3))
        self.fake.requests.clear()
        self.collect()
        self.assertEqual((self.fake.requests.count("issues"), self.fake.requests.count("forks")), (1, 1))
        found = self.rows("SELECT kind, day, number FROM past WHERE day > '2026' ORDER BY kind")
        self.assertEqual(
            found,
            [("forks", self.fake.day(3), 1), ("issues", self.fake.day(4), 1), ("issues closed", self.fake.day(5), 1)],
        )

    def test_a_past_that_is_too_long(self):  # G17
        self.replace(past, "PAST_LIMIT", 5)
        self.fake.add("octo/tool", forks=["2025-02-01"] * 6, stars={"2025-02-01": 6})
        self.collect()
        self.assertEqual(self.rows("SELECT kind, too_many FROM recovered WHERE until IS NULL"), [("forks", 6)])
        self.replace(past, "PAST_LIMIT", 6)
        self.collect()
        self.assertEqual(self.recovered()["forks"], "2026-06-15")

    def test_the_past_leaves_requests_to_the_others(self):
        self.fake.add("octo/tool", forks=["2025-02-01"] * 300)
        self.fake.left = past.RESERVE + 2
        failures = self.collect(clean=False).failures
        self.assertEqual([failure[1] for failure in failures], ["past of the forks"])
        self.assertIn("It will be read later", failures[0][2])
        self.assertEqual(self.rows("SELECT forks FROM counts"), [(300,)])
        self.fake.left = past.RESERVE + 4
        self.collect()


class AfterADamage(Collections):
    """A copy takes the place of a damaged history, and one collection fills the gap."""

    def setUp(self):
        super().setUp()
        self.fake.add(
            "octo/tool", stars={"2025-01-05": 2}, forks=["2025-02-01"], releases=[release("v1", "2026-01-01", 5)]
        )
        self.fake.add("octo/late", created="2026-05-20")

    def live(self, days):
        """Something of each kind happens every day, and it is collected every day."""
        for number in range(days):
            self.fake.advance(days=1)
            for name, size in (("octo/tool", 10), ("octo/late", 3)):
                repository, day = self.fake.repositories[name], self.fake.day(1)
                repository["views"][day] = (size + number, size)
                repository["clones"][day] = (size * number, 1)
                repository["stars"][day] = size + number
                repository["forks"].append(day)
                repository["issues"].append(issue("alice", self.fake.ago(hours=20), title=f"Day {number}", name=name))
                repository["pulls"].append(
                    issue("bob", self.fake.ago(hours=19), closed=self.fake.ago(hours=2), name=name)
                )
                repository["referrers"] = [{"referrer": "news.example", "count": 5 + number, "uniques": 2}]
            self.fake.repositories["octo/tool"]["releases"][0]["assets"][0]["download_count"] += 7
            self.collect()

    def content(self, *tables):
        return {table: set(self.rows(f"SELECT * FROM {table}")) for table in tables}

    def series(self):
        """What the window draws."""
        store = open_history()
        self.addCleanup(store.close)
        return {
            (repository.name, key): repository.series[key]
            for repository in figures.load(store, {**self.settings, "accounts": {"octo": True}})
            for key in figures.METRICS
        }

    def at_the_end_of(self, day, name, key):
        """The true total, from what the invented GitHub holds."""
        found, day = self.fake.repositories[name][key], day.isoformat()
        if key == "stars":
            return sum(number for given, number in found.items() if given <= day)
        if key == "forks":
            return sum(created <= day for created in found)
        return sum(item["createdAt"][:10] <= day < (item["closedAt"] or "9")[:10] for item in found)

    def compare_after(self, days, *tables):
        """Collects after a damage, and after none, when the last copy is this old. Returns both series."""
        self.live(3)
        old = config.data_folder() / "backups" / f"history-{self.fake.now.date()}.sqlite3"
        kept = old.read_bytes()
        self.live(days - 1)
        self.fake.advance(days=1)
        healthy = shutil.copytree(config.data_folder(), self.folder / "healthy")
        self.collect()
        expected, series = self.content(*tables), self.series()
        shutil.rmtree(config.data_folder())
        shutil.copytree(healthy, config.data_folder())
        shutil.rmtree(config.data_folder() / "backups")
        config.make_folder(old.parent)
        old.write_bytes(kept)
        config.history_file().write_bytes(b"damaged" * 5000)
        self.collect()
        for table, rows in self.content(*tables).items():
            with self.subTest(table):
                self.assertEqual(rows, expected[table])
        self.assertEqual(len(self.rows("SELECT * FROM notes")), 1)
        return self.series(), series

    def test_the_copy_of_the_day_before_loses_nothing(self):
        every = [table for table in expected() if table not in ("runs", "failures", "notes")]
        found, series = self.compare_after(1, *every)
        self.assertEqual(found, series)

    def test_the_copy_of_nine_days_before_loses_what_has_no_date(self):
        """GitHub does not say how many downloads and watchers there were on a day of the past.

        The dates of the stars, forks, issues and pull requests give the totals at the end of these days, and not at
        the hour of the collection.
        """
        found, series = self.compare_after(9, "releases", "events", "attention", "cursors", "repositories")
        today = self.fake.now.date()
        gap = {today - timedelta(days=number) for number in range(1, 9)}
        for (name, key), values in series.items():
            again = found[name, key]
            with self.subTest(name=name, key=key):
                if key in ("downloads", "watchers"):
                    self.assertEqual(again, {day: number for day, number in values.items() if day not in gap})
                elif figures.METRICS[key].kind == figures.STOCK:
                    self.assertEqual(again, {**values, **{day: self.at_the_end_of(day, name, key) for day in gap}})
                else:
                    self.assertEqual(again, values)

    def test_the_collector_finds_what_sqlite_does_not_see(self):
        self.live(2)
        with contextlib.closing(sqlite3.connect(config.history_file())) as history, history:
            history.execute("CREATE TABLE other AS SELECT * FROM past")
            history.execute("DROP TABLE past")
            history.execute("ALTER TABLE other RENAME TO past")
            history.execute("UPDATE past SET day = 'someday'")
        self.collect()
        self.assertIn("The history was damaged", self.rows("SELECT text FROM notes")[0][0])
        self.assertEqual(self.rows("SELECT count(*) FROM past WHERE day = 'someday'"), [(0,)])

    def test_a_copy_that_cannot_be_made_is_said(self):
        self.replace(Store, "copy_to", mock.Mock(side_effect=sqlite3.OperationalError("database or disk is full")))
        result = self.collect(clean=False)
        failure = "This computer", "daily copy of the history", "database or disk is full"
        self.assertEqual((result.collected, result.problem, result.failures), (2, "", [failure]))
        self.assertEqual(self.rows("SELECT name, what, reason FROM failures"), [failure])


class Repositories(Collections):
    """F9, F12: which repositories are followed, whatever becomes of them."""

    def followed(self):
        store = open_history()
        self.addCleanup(store.close)
        return [row["name"] for row in store.repositories() if config.is_followed(row, self.settings, "octo")]

    def test_renamed(self):
        day = self.fake.day(1)
        self.fake.add(
            "octo/old",
            stars={"2025-01-01": 50},
            views={day: (10, 3)},
            issues=[issue("alice", self.fake.ago(days=1), name="octo/old")],
        )
        self.collect()
        self.fake.rename("octo/old", "octo/new")
        self.collect()
        self.assertEqual(self.rows("SELECT name FROM repositories"), [("octo/new",)])
        self.assertEqual(self.rows("SELECT name FROM names"), [("octo/old",)])
        self.assertEqual(self.traffic("octo/new"), {day: (10, 3, 0, 0)})
        self.assertEqual(self.rows("SELECT count(*) FROM counts"), [(1,)])
        self.assertIn("/octo/new/", self.rows("SELECT url FROM attention")[0][0])

    def test_another_repository_takes_the_old_name(self):
        self.fake.add("octo/tool", stars={"2025-01-01": 50})
        self.collect()
        self.fake.rename("octo/tool", "octo/tool-1")
        self.fake.add("octo/tool", stars={"2025-01-01": 2})
        self.collect()
        found = self.rows("SELECT name, stars FROM counts JOIN repositories ON id = repository ORDER BY name")
        self.assertEqual(found, [("octo/tool", 2), ("octo/tool-1", 50)])

    def test_deleted_then_back(self):
        self.fake.add("octo/one")
        gone = self.fake.add("octo/two", stars={"2025-01-01": 5})
        self.collect()
        del self.fake.repositories["octo/two"]
        self.fake.advance(days=1)
        self.collect()
        self.assertEqual(self.rows("SELECT gone FROM repositories ORDER BY name"), [(None,), ("2026-06-16",)])
        self.assertEqual(self.rows("SELECT stars FROM counts WHERE repository = 2"), [(5,)])
        self.fake.repositories["octo/two"] = gone
        self.collect()
        self.assertEqual(self.rows("SELECT gone FROM repositories WHERE id = 2"), [(None,)])

    def test_rules_of_the_preferences(self):
        self.fake.organisations = {"guild": None}
        for name, facts in {
            "octo/public": {}, "octo/private": {"private": True}, "octo/fork": {"fork": True},
            "octo/old": {"archived": True}, "guild/site": {},
        }.items():  # fmt: skip
            self.fake.add(name, **facts)
        self.collect()
        self.assertEqual(self.followed(), ["octo/public"])
        self.settings.update(private=True, accounts={"guild": True})
        self.collect()
        self.assertEqual(self.followed(), ["guild/site", "octo/private", "octo/public"])
        store = open_history()
        self.addCleanup(store.close)
        store.choose(store.find(name="octo/public"), False)
        store.choose(store.find(name="octo/old"), True)
        self.assertEqual(self.followed(), ["guild/site", "octo/old", "octo/private"])

    def test_added_by_any_of_its_addresses(self):
        self.fake.add("others/lib.js", permission="READ")
        addresses = (
            "others/lib.js", " https://github.com/others/lib.js ", "github.com/others/lib.js/issues/3#top",
            "http://www.github.com/others/lib.js?tab=readme-ov-file", "git@github.com:others/lib.js.git",
            "https://github.com/others/lib.js/tree/main/src",
        )  # fmt: skip
        for address in addresses:
            with self.subTest(address):
                self.assertEqual(add_by_name(address), "others/lib.js")
        for address in ("", "lib.js", "https://github.com/others", "https://gitlab.com/others/lib.js", "a/b/c"):
            with self.subTest(address), self.assertRaisesRegex(github.Problem, "owner/name"):
                add_by_name(address)
        with self.assertRaises(github.NotFound):
            add_by_name("others/nothing")

    def test_many_repositories(self):
        for number in range(23):
            self.fake.add(f"octo/r{number}")
        result = self.collect()
        self.assertEqual((result.followed, result.collected), (23, 23))

    def test_what_waits_for_the_longest_is_first(self):
        """If GitHub stops each collection before the end, they are not always the same ones that are left out."""
        self.replace(collect_module, "SEVERAL", 1)
        for number in range(4):
            self.fake.add(f"octo/r{number}")
        self.collect()
        read = []
        for _ in range(4):
            self.fake.advance(days=1)
            self.fake.requests.clear()
            self.fake.held = self.two_are_read
            result = self.collect(clean=False)
            self.assertEqual((result.followed, result.collected), (4, 2))
            self.fake.held, self.fake.limit_after = lambda _name: False, None
            query = "SELECT repository FROM cursors WHERE source = 'everything' AND at LIKE ? || '%'"
            read.append([number for (number,) in self.rows(query, self.fake.day(0))])
        self.assertEqual(read, [[1, 2], [3, 4], [1, 2], [3, 4]])

    def two_are_read(self, name):
        if name.endswith("/traffic/views") and sum(one.endswith("/traffic/views") for one in self.fake.requests) > 2:
            self.fake.limit_after = 0
        return False


class Several(Collections):
    """Several repositories are read at the same time. The history is the same as with one after the other."""

    def many(self, number):
        ago, talk = self.fake.ago, [word("alice", self.fake.ago(hours=2)), word("octo", self.fake.ago(hours=1))]
        for n in range(number):
            name = f"octo/r{n:02}"
            closed = [ago(hours=1) if d % 2 else None for d in range(n % 4)]
            self.fake.add(
                name,
                stars={self.fake.day(40): n}, forks=[self.fake.day(9)] * (n % 3), watchers=n,
                views={self.fake.day(d): (n + d, d) for d in range(1, 14)}, clones={self.fake.day(2): (n, 1)},
                referrers=[{"referrer": "example.org", "count": n + 1, "uniques": 1}],
                paths=[{"path": f"/{name}", "count": 3, "uniques": 1}],
                releases=[release("v1", "2026-02-01", n)] * (n % 2), tests="FAILURE" if n % 7 == 0 else None,
                issues=[issue("bob", ago(days=d), talk, name=name, closed=end) for d, end in enumerate(closed)],
                pulls=[issue("carol", ago(days=3), name=name)] * (n % 5 == 0),
            )  # fmt: skip

    def tables(self):
        """All that is known, without the dates of the collections and the numbers that only depend on the order."""
        found = {}
        store = open_history()
        for (name,) in store.connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            columns = [row[1] for row in store.connection.execute(f"PRAGMA table_info({name})")]
            shown = [c for c in columns if (name, c) not in {("runs", "started"), ("runs", "finished")}]
            rows = store.connection.execute(f"SELECT {', '.join(shown)} FROM {name}").fetchall()
            found[name] = sorted((tuple(row) for row in rows), key=repr)
        store.close()
        return found

    def at_once(self):
        """How many repositories are read at the same time. Their first requests wait for one another."""
        found, first = [], []

        def held(name):
            if "/traffic/views" not in name:
                return False
            first.append(time.monotonic())
            found.append(sum(name.endswith("/traffic/views") for name in self.fake.busy))
            return time.monotonic() < first[0] + 0.25

        with mock.patch.object(self.fake, "held", held):
            result = self.collect(clean=False)
        return max(found), result

    def test_the_same_history_as_one_after_the_other(self):
        self.many(18)
        self.fake.repositories["octo/r03"]["permission"] = "READ"
        self.fake.repositories["octo/r05"]["forbidden"] = ["issues", "defaultBranchRef"]
        # The first thing that is asked of a repository, and the last one of another that comes before
        self.fake.failures = {"/r09/traffic": NO_RIGHT, "/r07/releases": (502, "Bad gateway")}
        self.fake.left = past.RESERVE + 9  # not enough for the past of all of them
        chance, answer = random.Random(3), self.fake.refusal
        self.replace(self.fake, "refusal", lambda name: time.sleep(chance.random() / 100) or answer(name))
        found = []
        for several in (1, collect_module.SEVERAL, collect_module.SEVERAL):
            self.replace(collect_module, "SEVERAL", several)
            shutil.rmtree(self.folder / "data", ignore_errors=True)
            now, tables = self.fake.now, []
            for _ in range(2):  # the first day, then the next one
                result = self.collect(clean=False)
                self.assertEqual((result.problem, result.followed, result.collected), ("", 18, 18))
                tables.append(self.tables())
                self.fake.advance(days=1)
            self.fake.now = now
            found.append((tables, result.failures))
        self.assertGreater(sum(map(len, found[0][0][1].values())), 600)
        self.assertTrue(1 < sum(reason == past.LATER for *_, reason in found[0][1]) < 20, found[0][1])
        self.assertEqual(found[0], found[1])
        self.assertEqual(found[1], found[2])

    def test_one_thread_for_each_repository(self):
        self.fake.add("octo/r0")
        self.assertEqual(self.at_once()[0], 1)
        for number in range(1, 5):
            self.fake.add(f"octo/r{number}")
        self.assertEqual(self.at_once()[0], 5)
        for number in range(5, 40):
            self.fake.add(f"octo/r{number}")
        self.assertEqual(self.at_once()[0], collect_module.SEVERAL)
        self.assertLessEqual(self.fake.most, collect_module.SEVERAL)

    def test_one_at_a_time_after_github_asked_to_go_slower(self):
        for number in range(5):
            self.fake.add(f"octo/r{number}")
        self.fake.failures = {"/traffic/": (403, "You have exceeded a secondary rate limit")}
        most, result = self.at_once()
        self.assertTrue(result.problem.startswith(github.TOO_FAST), result.problem)
        self.assertEqual((most, result.collected, len(self.rows("SELECT * FROM traffic"))), (5, 0, 0))
        self.fake.failures = {}
        for _ in range(3):
            most, result = self.at_once()
            self.assertEqual((most, result.problem, result.collected), (1, "", 5))
        store = open_history()
        with store.writing():
            store.connection.execute("UPDATE runs SET started = '2020-01-01T00:00:00Z'")
        store.close()
        self.assertEqual(self.at_once()[0], 5, "not for ever")

    def test_several_collections_in_the_same_minute(self):
        """Somebody asks for updates again and again: GitHub counts them together, and so does each one."""
        self.many(6)
        self.collect()
        running.spent_file().unlink()  # each answer counted for much less than now
        self.replace(github.Pace, "MINUTE", 1)
        self.replace(github.Pace, "LEAST", 1)  # so 80 requests are allowed in a second, of which 50 for GraphQL
        asked, answer = [], self.fake.refusal
        self.replace(self.fake, "refusal", lambda name: asked.append((time.monotonic(), name)) or answer(name))
        for _ in range(5):
            self.collect()
        questions = [moment for moment, name in asked if "/" not in name]
        for moments, most in (([moment for moment, _ in asked], 80), (questions, 50)):
            self.assertLessEqual(max(sum(end - 0.9 < one <= end for one in moments) for end in moments), most)
        self.assertGreater(len(asked), 200)
        self.assertLess(asked[-1][0] - asked[0][0], 15, "three seconds are enough on an idle computer")

    def test_a_damaged_file_prevents_nothing(self):
        self.fake.add("octo/tool")
        for text in ("{", '{"spent": 5}', '{"spent": [[["yesterday", null]], 5]}', '{"spent": [[[1]]]}', "[]"):
            config.write(running.spent_file(), text)
            self.collect()
            self.assertEqual(len(config.read_json(running.spent_file())["spent"]), 2)

    def test_nothing_is_asked_for_nothing(self):
        """The disk is full in the middle: those that are being read stop too."""
        self.many(40)
        save, written = Store.save_counts, []

        def full(store, repository, *values):
            written.append(repository)
            if len(written) > 5:
                raise sqlite3.OperationalError("database or disk is full")
            save(store, repository, *values)

        self.replace(Store, "save_counts", full)
        self.fake.delay = 0.01
        with self.assertRaises(sqlite3.OperationalError):
            self.collect()
        self.assertFalse([one.name for one in threading.enumerate() if "ThreadPool" in one.name])
        for table in ("counts", "traffic"):  # nothing is left of the one that could not be written
            self.assertEqual(self.rows(f"SELECT count(DISTINCT repository) FROM {table}"), [(5,)])
        run = self.rows("SELECT followed, collected, problem FROM runs")
        self.assertEqual(run, [(40, 5, "The program failed: database or disk is full.")])
        self.assertLess(sum("/traffic/views" in name for name in self.fake.requests), 5 + 2 * collect_module.SEVERAL)


class Progress(Collections):
    """What the bar of the window shows: it only grows, at each answer of GitHub, and reaches its end."""

    def setUp(self):
        super().setUp()
        self.told = []
        tell = running.Progress._tell

        def told(progress, **news):
            tell(progress, **news)
            self.told.append(running.progress())

        self.replace(running.Progress, "_tell", told)

    def check(self, repositories):
        self.told.clear()
        self.fake.requests.clear()
        self.collect()
        shares = [told["share"] for told in self.told]
        known = shares[shares.count(None) :]
        self.assertEqual(shares[: shares.count(None)], [None] * shares.count(None), "it goes back")
        self.assertEqual((known[0], known[-1], known), (0, 1, sorted(known)))
        self.assertGreater(len(set(known)), len(self.fake.requests) - 2, "the account and its repositories come before")
        self.assertLess(max(after - before for before, after in zip(known, known[1:])), 0.4 / repositories**0.5)
        return [told for told in self.told if told["total"]]

    def test_one_repository_with_a_long_past(self):
        issues = [issue("alice", self.fake.ago(days=n % 300), closed=self.fake.ago()) for n in range(720)]
        self.fake.add("octo/tool", issues=issues, forks=["2026-01-01"], stars={"2026-01-01": 5})
        told = self.check(1)
        self.assertEqual({(one["what"], one["done"], one["total"]) for one in told},
                         {("figures", 0, 1), ("figures", 1, 1), ("past", 0, 1), ("past", 1, 1)})  # fmt: skip
        day = max(one["share"] for one in told if one["what"] == "figures")
        self.assertGreater(1 - day, 0.4, "eight pages of issues weigh more than a single request")
        self.fake.advance(days=1)
        self.assertEqual({one["what"] for one in self.check(1)}, {"figures"})

    def test_forty_repositories(self):
        for number in range(40):
            values = {"permission": "READ"} if number % 9 == 8 else {"releases": [release("v1", "2026-02-01", 3)]}
            self.fake.add(f"octo/r{number:02}", stars={"2026-01-01": number}, **values)
        told = self.check(40)
        for what in ("figures", "past"):
            done = [one["done"] for one in told if one["what"] == what]
            self.assertEqual((sorted(set(done)), done), (list(range(41)), sorted(done)))
            self.assertEqual({one["total"] for one in told if one["what"] == what}, {40})
        numbers = [number for (number,) in self.rows("SELECT id FROM repositories")]
        written = told[-1]["written"]
        self.assertEqual((sorted(written[:40]), len(written)), (sorted(numbers), 40 * 5), "each one when it is known")

    def test_what_fails_does_not_make_it_go_back(self):
        for number in range(4):
            self.fake.add(f"octo/r{number}", issues=[issue("alice", self.fake.ago(days=3), name=f"octo/r{number}")])
        self.collect()
        self.fake.advance(days=3)
        self.fake.repositories.pop("octo/r1")
        self.fake.refused.add("octo/r2")
        self.fake.failures = {"octo/r0/traffic": (500, "broken"), "^issues$": (500, "broken")}
        self.told.clear()
        self.collect(clean=False)
        known = [told["share"] for told in self.told if told["share"] is not None]
        self.assertEqual((known[-1], known), (1, sorted(known)))

    def test_what_a_killed_collection_told_is_not_shown_again(self):
        self.fake.add("octo/tool")
        for look in (True, False):
            config.write(running.progress_file(), '{"share": 0.9, "total": 1}')
            if look:
                self.assertIsNone(running.progress())
                self.assertFalse(running.progress_file().exists(), "the next one may begin while somebody reads it")
            with running.collection():
                self.assertIsNone(running.progress())
            self.assertFalse(running.progress_file().exists())


class Concurrency(Collections):
    """F11: one collection at a time, and an interruption damages nothing."""

    def start(self):
        code = (
            "import signal, sys; from gpm.command import main;"
            # Since version 5.3, bash makes everything that run_tests.sh starts in the background deaf to Ctrl+C
            " signal.signal(signal.SIGINT, signal.default_int_handler);"
            " sys.exit(main(['--once', '--no-notification']))"
        )
        return subprocess.Popen(
            [sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )

    def test_two_collections_at_once(self):
        for number in range(3):
            self.fake.add(f"octo/r{number}")
        self.fake.delay = 0.05
        first = self.start()
        while not running.progress():
            time.sleep(0.01)
        self.assertFalse(running.PATIENCE > 5)
        self.replace(running.collection.__wrapped__, "__defaults__", (0.1,))
        self.assertTrue(collect().busy)
        self.assertEqual(self.rows("SELECT count(*) FROM runs"), [(0,)], "reading must not wait")
        output, errors = first.communicate(timeout=30)
        self.assertEqual((first.returncode, output.strip()), (0, "Collected 3 of 3 repositories."))
        self.assertIn("as asked by GPM_GITHUB_API", errors)  # it is said where the token goes
        self.assertIsNone(running.progress())

    def test_a_home_on_a_network_drive(self):
        """NFS gives such a lock only to who may write in the file."""
        lock = fcntl.flock

        def strict(file, operation):
            if fcntl.fcntl(file, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
                raise OSError(errno.EBADF, os.strerror(errno.EBADF))
            lock(file, operation)

        self.replace(fcntl, "flock", strict)
        self.fake.add("octo/tool")
        self.assertEqual(self.collect().collected, 1)
        with running.collection():
            running.Progress(self.fake.ago()).tell()
            self.assertEqual(running.progress()["total"], 0)
        self.assertFalse(running.is_running())

    def test_killed_in_the_middle(self):
        """A repository is written at once or not at all."""
        for number in range(3):
            self.fake.add(f"octo/r{number}", views={self.fake.day(1): (3, 1)})
        self.fake.held = lambda name: "/r0/" not in name and "popular/paths" in name
        process = self.start()
        while len((running.progress() or {}).get("written", [])) < 1 or len(self.fake.busy) < 2:
            time.sleep(0.01)
        process.kill()
        process.communicate()
        self.assertIsNone(running.progress())
        self.assertEqual(self.rows("SELECT name FROM counts JOIN repositories ON id = repository"), [("octo/r0",)])
        self.assertEqual(self.rows("SELECT count(*), sum(views) FROM traffic"), [(14, 3)])
        self.fake.held = lambda name: False
        self.assertEqual(self.collect().collected, 3)

    def test_stopped_in_a_terminal(self):
        """With Ctrl+C: what was read is kept, and nothing more is asked."""
        for number in range(3):
            self.fake.add(f"octo/r{number}")
        self.fake.held = lambda name: "/r0/" not in name and "popular/paths" in name
        process = self.start()
        while len((running.progress() or {}).get("written", [])) < 1 or len(self.fake.busy) < 2:
            time.sleep(0.01)
        process.send_signal(signal.SIGINT)
        time.sleep(0.2)
        asked, self.fake.held = len(self.fake.requests), lambda name: False
        output, errors = process.communicate(timeout=30)
        self.assertEqual((process.returncode, output, errors.splitlines()[1:]), (130, "", ["Stopped."]))
        self.assertEqual(len(self.fake.requests), asked)
        self.assertEqual(self.rows("SELECT name FROM counts JOIN repositories ON id = repository"), [("octo/r0",)])

    def test_stopped_while_it_is_loaded(self):
        """Ctrl+C at once: no page of errors in the terminal either."""
        (self.folder / "sqlite3.py").write_text("raise KeyboardInterrupt\n")  # as if it came at this moment
        environment = {**os.environ, "PYTHONPATH": str(self.folder)}
        for program in ("collector.py", "github_project_monitor.py"):
            command = sys.executable, str(ROOT / program), "--status"
            done = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (130, "", ""), program)

    def test_writing_does_not_wait_for_the_network(self):
        self.fake.add("octo/tool")
        self.fake.held = lambda name: "/traffic/" in name
        process = self.start()
        while not any("traffic" in request for request in self.fake.requests):
            time.sleep(0.01)
        store = open_history()
        self.addCleanup(store.close)
        store.mark("done", [{"url": "https://github.com/x", "at": "2026-06-15T00:00:00Z"}])  # else it is “locked”
        self.fake.held = lambda name: False
        process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0)

    def test_first_opening_by_several_processes(self):
        code = "from gpm.opening import open_history; print(open_history().value('SELECT count(*) FROM runs'))"
        processes = [subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE) for _ in range(6)]
        self.assertEqual([process.communicate()[0].strip() for process in processes], [b"0"] * 6)


if __name__ == "__main__":
    unittest.main()
