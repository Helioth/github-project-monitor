"""How GitHub is asked: the connections, the pace and the refusals, for several threads at the same time."""

import base64
import heapq
import os
import socket
import threading
import time
import unittest
from collections import deque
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
        self.replace(self.fake, "rest", lambda path, _: (301, None, {"Location": f"{other.address}{path}"}))
        self.client.pauses = 0, 0
        with self.assertRaisesRegex(github.Problem, "it has moved"):
            self.ask()
        self.assertEqual((len(self.fake.requests), other.requests), (1, []), "and the answer would be the same again")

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
                    github.Client("invented", pauses=()).get("/repos/octo/tool")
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
    """What GitHub allows in a minute: 90 seconds of work, of which 60 for GraphQL, and 900 requests."""

    def setUp(self):
        super().setUp()
        self.now = 1000
        self.replace(github, "time", SimpleNamespace(monotonic=lambda: self.now))

    def work(self, pace, requests, threads=16):
        """As these threads would, with a clock of our own. Returns [(when it was answered, when it was asked)…]."""
        waiting, running, answered = deque(requests), [], []
        while waiting or running:
            pause = 0
            while waiting and len(running) < threads and not (pause := pace.pause()):
                pace.begin(self.now)
                heapq.heappush(running, (self.now + waiting.popleft(), self.now))
            self.now = max(self.now, min([moment for moment, _ in running[:1]] + [self.now + pause] * bool(pause)))
            while running and running[0][0] <= self.now:
                there, asked = heapq.heappop(running)
                answered.append((there, asked))
                pace.end(asked, there - asked < github.TIMEOUT)
        return answered

    @staticmethod
    def worst(answered):
        """In any minute: the seconds of work, and the number of requests."""
        spans = [[there - asked for there, asked in answered if end - 60 < there <= end] for end, _ in answered]
        return max(map(sum, spans)), max(map(len, spans))

    def test_within_the_limits_of_github(self):
        short, long = [0.3] * 500, [0.9] * 300
        for name, requests in {
            "short answers": short,
            "long ones": long,
            "both": [took for pair in zip(short, long) for took in pair],
            "the longest are asked when nearly nothing is left": [*[0.3] * 255, *long],
            "very short": [0.001] * 2000,
            "very long": [4] * 100,
            "the longest, and nothing is known yet": [10] * 40,
            "one in ten is slow": ([0.4] * 9 + [3]) * 40,
            "one in twenty is very slow": ([0.4] * 19 + [5]) * 25,
        }.items():
            with self.subTest(name):
                start = self.now = self.now + 1000
                answered = self.work(github.Pace(80), requests)
                seconds, number = self.worst(answered)
                self.assertEqual(len(answered), len(requests))
                self.assertLessEqual(seconds, 90)
                self.assertLessEqual(number, 900)
                minutes = int(sum(max(took, 0.1) for took in requests) / 76)  # nothing waits longer than it must
                self.assertLess(self.now - start, 60 * minutes + 20)

    def test_nothing_waits_without_a_reason(self):
        start, pace = self.now, github.Pace(80)
        pace.add([(start, 0.3)])  # a collection asks first who you are
        self.work(pace, [0.3] * 250)
        self.assertLess(self.now - start, 5, "75 seconds of work, 16 at the same time")
        start = self.now = self.now + 1000
        self.work(github.Pace(80), [30, 30, 30] + [0.4] * 100, threads=4)
        self.assertLess(self.now - start, 34, "three answers that never come count for ten seconds each, and no more")
        start, pace = self.now + 1000, github.Pace(80)
        self.now = start
        pace.add([(start, 0.3)])
        self.work(pace, [30] * 16 + [0.4] * 150)
        self.assertLess(self.now - start, 40, "the network was lost for 30 seconds: this is not a limit of GitHub")

    def test_what_others_have_just_asked(self):
        """Another collection, a moment ago. The clock begins again with the computer: what it says may be later."""
        pace = github.Pace(80)
        pace.add([(self.now - 61, 70), (self.now - 30, 50), (self.now - 10, 25), (self.now + 5000, 70)])
        self.assertEqual(list(pace.spent), [(self.now - 30, 50), (self.now - 10, 25)])
        pace.add([(self.now - 10, 25), (self.now - 5, 1)])
        self.assertEqual(sum(seconds for _, seconds in pace.spent), 76, "nothing is counted twice")
        self.assertEqual(pace.pause(), 30)
        self.now += 31
        self.assertEqual(pace.pause(), 0)

    def test_each_request_is_counted(self):
        self.replace(self.client, "_exchange", self.slow)
        self.client.get("/repos/octo/tool/traffic/views")
        self.client.graphql(queries.LOGIN)
        self.wait = 30
        self.client.get("/repos/octo/tool/traffic/views")
        self.failing = True
        with self.assertRaises(github.Unreachable):
            self.client.get("/repos/octo/tool/traffic/views")
        spent = [[seconds for _, seconds in pace.spent] for pace in self.client.paces]
        self.assertEqual(spent, [[2, 2, 10], [2]], "GraphQL has a limit of its own; GitHub gives up after 10 seconds")
        self.assertEqual([pace.asked for pace in self.client.paces], [[], []])

    failing, wait = False, 2

    def slow(self, _address, _data):
        self.now += self.wait
        if self.failing:  # the network, and not GitHub
            raise github.Unreachable("")
        return 200, {}, b'{"data": {"viewer": {}}}'


class Waiting(Asking):
    def setUp(self):
        super().setUp()
        self.told = []
        self.client.paused = self.told.append
        for pace in self.client.paces:
            pace.add([(time.monotonic() - 1, 79.9)])  # nothing more is allowed for 59 seconds

    def test_until_github_asks_to_stop(self):
        """Those that wait for the next minute stop at once, and ask nothing more."""
        with ThreadPoolExecutor(8) as pool:
            asked = [pool.submit(self.ask) for _ in range(8)]
            while len(self.told) < 8:
                time.sleep(0.01)
            start = time.monotonic()
            self.client.stop(github.RateLimited("Slower."))
            self.client.stop(github.Unreachable("Later."))
            reasons = {str(one.exception()) for one in asked}
        self.assertLess(time.monotonic() - start, 20)
        self.assertEqual((reasons, self.fake.requests), ({"Slower."}, []))
        self.assertTrue(all(57 < seconds < 60 for seconds in self.told), self.told)

    def test_for_graphql_only(self):
        """What is not asked yet takes nobody's place."""
        self.client.paces[0].spent.clear()
        with ThreadPoolExecutor(1) as pool:
            question = pool.submit(self.client.graphql, queries.LOGIN)
            while not self.told:
                time.sleep(0.01)
            self.assertEqual((self.ask(), [pace.asked for pace in self.client.paces]), (10, [[], []]))
            self.client.stop(github.RateLimited("Slower."))
            self.assertEqual(str(question.exception()), "Slower.")
        self.assertEqual(self.fake.requests, ["/repos/octo/tool/traffic/views"])

    def test_until_it_is_allowed(self):
        self.replace(github.Pace, "MINUTE", 1.3)
        self.assertEqual(self.ask(), 10)
        self.assertEqual(self.fake.requests, ["/repos/octo/tool/traffic/views"])
        self.assertTrue(0 < self.told[0] < 0.3, self.told)

    def test_between_two_tries(self):
        """A failure of a moment is tried again a few seconds later: not if GitHub asks to stop meanwhile."""
        client = github.Client("invented", pauses=(30,))
        self.addCleanup(client.close)
        self.fake.failures = {"views": (502, "Bad gateway")}
        with ThreadPoolExecutor(1) as pool:
            asked = pool.submit(client.get, "/repos/octo/tool/traffic/views")
            while not self.fake.requests:
                time.sleep(0.01)
            time.sleep(0.05)
            client.stop(github.RateLimited("Slower."))
            self.assertEqual(str(asked.exception(timeout=1)), "Slower.")
        self.assertEqual(len(self.fake.requests), 1)


if __name__ == "__main__":
    unittest.main()
