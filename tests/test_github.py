"""How GitHub is asked: the connections, the pace and the refusals, for several threads at the same time."""

import base64
import os
import socket
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from fake_github import FakeGitHub
from helpers import TestCase

from gpm import github, queries


class Asking(TestCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeGitHub()
        self.addCleanup(self.fake.close)
        self.replace(github, "API", self.fake.address)
        self.fake.add("octo/tool", views={self.fake.day(1): (10, 3)})
        self.client = github.Client("invented", pauses=())  # a failure is not tried again
        self.addCleanup(self.client.close)

    def ask(self, _number=0):
        return self.client.get("/repos/octo/tool/traffic/views", per="day")["views"][-1]["count"]


class Connections(Asking):
    def test_one_stays_open(self):
        self.assertEqual([self.ask() for _ in range(5)], [10] * 5)
        self.assertEqual(self.client.graphql(queries.LOGIN)[0], {"viewer": {"login": "octo"}})
        self.fake.failures = {"clones": (404, "Not Found")}
        with self.assertRaises(github.NotFound):
            self.client.get("/repos/octo/tool/traffic/clones")
        self.assertEqual((self.ask(), self.fake.connections), (10, 1))

    def test_one_for_each_thread(self):
        self.fake.delay = 0.01
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(list(pool.map(self.ask, range(60))), [10] * 60)
        self.assertEqual((self.fake.most, self.fake.connections), (6, 6))

    def test_closed_by_github_meanwhile(self):
        """It is opened again at once: this is not a failure. Neither are the others, which are closed too."""
        self.fake.delay = 0.01
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(self.ask, range(8)))
            self.fake.leaves = True
            self.assertEqual(list(pool.map(self.ask, range(40))), [10] * 40)
        self.assertEqual(len(self.fake.requests), 48, "each request is answered once")

    def test_no_answer(self):
        """After the time that is allowed, and not once more for each connection that was open."""
        self.fake.delay = 0.01
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(self.ask, range(8)))
        self.replace(github, "TIMEOUT", 0.1)
        for connection in self.client.idle:
            connection.sock.settimeout(0.1)
        self.fake.requests.clear()
        self.fake.held = lambda name: True
        with self.assertRaisesRegex(github.Unreachable, "GitHub could not be reached .*timed out"):
            self.ask()
        self.assertEqual((len(self.fake.requests), self.client.idle), (1, []))

    def test_nobody_there(self):
        self.ask()
        self.fake.close()
        self.replace(github, "API", "http://127.0.0.1:9")
        self.client.close()
        with self.assertRaisesRegex(github.Unreachable, "refused"):
            self.ask()
        with self.assertRaises(github.Unreachable):
            self.client.graphql(queries.VIEWER)
        self.assertIs(self.client.stopped.__class__, github.Unreachable)

    def test_a_redirection_is_not_followed(self):
        """It would carry the token to an address that nobody checked."""
        other = FakeGitHub()
        self.addCleanup(other.close)
        self.replace(self.fake, "rest", lambda path, _: (302, None, {"Location": f"{other.address}{path}"}))
        with self.assertRaisesRegex(github.Failed, "302"):
            self.ask()
        self.assertEqual(other.requests, [])

    def test_through_a_proxy(self):
        self.replace(github, "API", github.GITHUB)
        for name in ("https_proxy", "HTTPS_PROXY", "no_proxy", "NO_PROXY"):
            os.environ.pop(name, None)
        with socket.create_server(("127.0.0.1", 0)) as proxy:
            place, asked = f"127.0.0.1:{proxy.getsockname()[1]}", []

            def refuse():
                for _ in range(3):
                    connection, _ = proxy.accept()
                    with connection:
                        asked.append(connection.recv(4096).decode())
                        connection.sendall(b"HTTP/1.1 407 Who are you?\r\n\r\n")

            thread = threading.Thread(target=refuse)
            thread.start()
            for given in (f"http://{place}", place, f"http://me:p%40ss@{place}/"):
                os.environ["https_proxy"] = given
                with self.assertRaisesRegex(github.Unreachable, "407 Who are you?"):
                    self.ask()
                self.client.stopped = None
            thread.join()
        self.assertTrue(all(text.startswith("CONNECT api.github.com:443 HTTP/1.") for text in asked), asked)
        self.assertFalse(any("invented" in text for text in asked), "the token is for GitHub only")
        secret = base64.b64encode(b"me:p@ss").decode()
        self.assertEqual([f"Basic {secret}" in text for text in asked], [False, False, True])
        os.environ["no_proxy"] = "example.org, github.com"
        self.assertEqual(self.client._connect().host, "api.github.com")


class Refusals(Asking):
    def test_the_first_one_stops_every_thread(self):
        """GitHub may ban a program that goes on when it is asked to wait."""
        self.fake.limit_after, self.fake.delay = 20, 0.01

        def ask(number):
            try:
                return self.ask(number)
            except github.RateLimited as reason:
                return str(reason)

        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(ask, range(200)))
        self.assertGreater(answers.count(10), 20 - 8)
        self.assertLessEqual(len(self.fake.requests), 20 + 8, "those that were already asked, and no other")
        self.assertEqual(len(set(answers)), 2)

    def test_a_right_that_is_missing_stops_nobody(self):
        self.fake.failures = {"clones": (403, "No")}
        with self.assertRaises(github.NotPermitted):
            self.client.get("/repos/octo/tool/traffic/clones")
        self.assertEqual((self.client.stopped, self.ask()), (None, 10))


class Pace(Asking):
    """As if any number of requests were asked at the same time: only the pace makes them wait."""

    def setUp(self):
        super().setUp()
        self.now, self.sent = 1000, []

        def sleep(seconds):
            self.assertGreater(seconds, 0)
            self.now += seconds

        self.replace(github, "time", SimpleNamespace(monotonic=lambda: self.now, sleep=sleep))

    def spend(self, pace, number, seconds):
        for _ in range(number):
            pace.wait()
            self.sent.append((self.now, seconds))
            pace.spend(seconds)

    def in_a_minute(self):
        """The most that was spent in any minute, and the number of requests."""
        spans = [[s for moment, s in self.sent if start <= moment < start + 60] for start, _ in self.sent]
        return max(sum(span) for span in spans), max(len(span) for span in spans)

    def test_within_the_limits_of_github(self):
        """90 seconds of work in a minute, and 900 requests. All that is allowed is used, and as soon as possible."""
        self.spend(github.Pace(78), 200, 0.375)
        self.assertEqual(self.now, 1000, "75 seconds: nothing waits")
        pace = github.Pace(78)
        self.sent.clear()
        self.spend(pace, 1000, 0.375)
        self.assertEqual(self.in_a_minute(), (78, 208))
        self.assertEqual(self.now, 1000 + 60 * (375 // 78))
        self.now += 60
        self.sent.clear()
        self.spend(pace, 3000, 0.001)
        self.assertLessEqual(self.in_a_minute()[1], 781)

    def test_each_request_is_counted(self):
        self.replace(self.client, "_exchange", self.slow)
        self.client.get("/repos/octo/tool/traffic/views")
        self.client.graphql(queries.LOGIN)
        self.failing = True
        with self.assertRaises(github.Unreachable):
            self.client.get("/repos/octo/tool/traffic/views")
        spent = [[seconds for _, seconds in pace.spent] for pace in self.client.paces]
        self.assertEqual(spent, [[2, 2, 2], [2]], "GraphQL has a limit of its own")

    failing = False

    def slow(self, _address, _data):
        self.now += 2
        if self.failing:
            raise github.Unreachable("")
        return 200, {}, b'{"data": {"viewer": {}}}'


if __name__ == "__main__":
    unittest.main()
