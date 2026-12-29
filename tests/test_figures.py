"""What the window says of a history: figures, comparisons, charts, words, colours. No window is needed."""

import unittest
from datetime import timedelta

import invented
from helpers import TestCase, d

from gpm import config, figures, scale, words
from gpm.opening import open_history
from gpm.store import stamp, utc_now

TODAY = d("2026-06-15")


def repository(number=1, born="2025-01-01", no_traffic=None, yours=False, **series):
    row = {"no_traffic": no_traffic, "permission": "ADMIN" if yours else "READ", "gone": None, "private": 1}
    found = figures.Repository(number, f"octo/tool-{number}", row, d(born))
    for key in figures.METRICS:
        found.series[key], found.provisional[key] = series.get(key, {}), set()
    return found


def daily(length, value=1, last=TODAY - timedelta(days=1), skip=()):
    """``length`` days up to yesterday, without some of them (days ago)."""
    return {last - timedelta(days=n): value for n in range(length) if n + 1 not in skip}


class Figures(unittest.TestCase):
    def figure(self, key, *repositories, period="30"):
        return figures.figure(list(repositories), key, period, TODAY)

    def test_who_maintains_it(self):
        """GitHub tells it. Until then, it is supposed to be you."""
        for permission, yours in (("ADMIN", True), ("WRITE", True), ("TRIAGE", False), ("READ", False), (None, True)):
            repository = figures.Repository(1, "octo/tool", {"permission": permission}, figures.OLDEST)
            self.assertEqual(repository.maintained, yours, permission)

    def test_views_are_added_and_visitors_are_not(self):
        tool = repository(views=daily(60, 10), visitors=daily(60, 4))
        self.assertEqual(self.figure("views", tool).value, "290")  # today is not known yet
        self.assertEqual(self.figure("visitors", tool).value, "4")
        self.assertIn("never added", self.figure("visitors", tool).help)

    def test_visitors_of_several_repositories(self):
        long, short = repository(1, visitors=daily(60, 4)), repository(2, visitors=daily(10, 6))
        self.assertEqual(self.figure("visitors", long, short).value, "10")  # each one by its own number of days

    def test_comparison(self):
        half = {**daily(30, 30), **daily(30, 20, TODAY - timedelta(days=31))}
        self.assertEqual(self.figure("views", repository(views=half)).change, "+50%")
        self.assertEqual(self.figure("views", repository(views=daily(60, 30))).change, "stable")

    def test_no_comparison_with_what_is_unknown(self):
        recent = self.figure("views", repository(views=daily(40, 30)))
        self.assertEqual(recent.change, "")
        self.assertIn("not enough is known of tool-1", recent.help)
        everything = self.figure("views", repository(views=daily(60, 30)), period="all")
        self.assertEqual((everything.value, everything.change), ("1,800", ""))

    def test_the_new_repositories_do_not_make_a_growth(self):
        old, new = repository(1, views=daily(80, 10)), repository(2, "2026-06-01", views=daily(14, 500))
        self.assertEqual(self.figure("views", new).change, "")
        self.assertIn("Not enough data", self.figure("views", new).help)
        self.assertEqual(self.figure("views", old).change, "stable")

    def test_a_percentage_is_that_of_the_sum_beside_it(self):  # H2
        quiet, popular = repository(1, views=daily(300, 11)), repository(2, views=daily(6, 4000))
        both = self.figure("views", quiet, popular)
        self.assertEqual((both.value, both.change), ("24,319", ""))
        self.assertIn("Not compared with the 30 days before: not enough is known of tool-2.", both.help)
        refused = repository(3, views=daily(300, 50, TODAY - timedelta(days=11)))
        self.assertEqual(self.figure("views", quiet, refused).change, "")
        young = repository(4, "2026-05-01", views=daily(45, 11))  # created during the period before: zero until then
        both = self.figure("views", quiet, young)
        self.assertEqual((both.value, both.change), ("638", "+33%"))
        self.assertIn("660 from 16 May to 14 Jun 2026, 495 in the 30 days before.", both.help)
        self.assertIn("Nothing is counted for tool-4 before its creation", both.help)

    def test_a_repository_that_arrives_late_is_not_a_growth(self):  # G3
        old = repository(1, downloads=dict.fromkeys(daily(365), 10))
        late = repository(2, downloads=daily(3, 5000), views=daily(3, 7))
        old.series["views"] = daily(365, 10)
        total = self.figure("downloads", old, late)
        self.assertEqual((total.value, total.change), ("5,010", ""))
        self.assertEqual(total.note, "1 of 2 repositories before 12 Jun")
        views = self.figure("views", old, late)
        self.assertEqual((views.value, views.note), ("311", "1 of 2 repositories before 12 Jun"))
        self.assertIn("tool-2 is known since 12 Jun: before, nothing is known of it", views.help)
        self.assertEqual(self.figure("views", old, repository(3, no_traffic="maintainers only")).note, "")
        self.assertEqual(self.figure("views", old, repository(3)).note, "1 of 2 repositories")
        self.assertEqual(self.figure("views", old, repository(3, born="2026-06-12", views=daily(3, 7))).note, "")

    def test_a_repository_that_is_not_read_any_more_is_said(self):
        old = repository(1, stars=daily(100, 5, TODAY))
        gone = repository(2, stars=daily(100, 7, TODAY - timedelta(days=20)))
        found = self.figure("stars", old, gone)
        self.assertEqual((found.value, found.note), ("12", "1 of 2 repositories since 26 May"))
        self.assertIn("The last known total of tool-2 is that of 26 May", found.help)

    def test_what_will_never_be_known(self):  # G16
        other = repository(no_traffic="GitHub shows it to its maintainers only.")
        found = self.figure("views", other)
        self.assertEqual((found.value, found.note), (words.UNKNOWN, "maintainers only"))
        self.assertIn("GitHub shows it to its maintainers only.", found.help)
        self.assertEqual(self.figure("stars", other).note, "no data yet")

    def test_a_traffic_that_is_refused_is_not_that_of_someone_else(self):  # J1
        reason = "GitHub does not allow it. Give the token the right."
        other = repository(1, no_traffic="its maintainers only")
        refused, known = repository(2, no_traffic=reason, yours=True), repository(3, views=daily(30, 2), yours=True)
        found = self.figure("views", other, refused)
        self.assertEqual((found.value, found.note), (words.UNKNOWN, "refused"))
        self.assertIn(reason, found.help)
        found = self.figure("views", other, refused, known)
        self.assertEqual((found.value, found.note), ("58", "1 of 2 repositories"), "yours is waited for")
        self.assertIn(f"The traffic of tool-2 is refused now. {reason}", found.help)
        self.assertNotIn(reason, self.figure("stars", refused).help)
        refused.series["views"] = daily(10, 5, TODAY - timedelta(days=20))
        found = self.figure("views", refused)
        self.assertEqual((found.value, found.note), ("50", "10 of 30 days"))
        self.assertIn(reason, found.help)

    def test_a_plan_without_the_traffic_is_not_waited_for(self):
        plan, right = f"{words.NOT_IN_PLAN}: Upgrade to GitHub Pro.", "Give the token the right."
        limited, known = repository(1, no_traffic=plan, yours=True), repository(2, views=daily(30, 2), yours=True)
        found = self.figure("views", limited)
        self.assertEqual((found.value, found.note), (words.UNKNOWN, "not in this plan"))
        self.assertIn(plan, found.help)
        self.assertEqual(self.figure("views", limited, known).note, "", "it will be so every day")
        refused = repository(3, no_traffic=right, yours=True)
        self.assertEqual(self.figure("views", limited, refused).note, "refused", "this one can be changed")
        self.assertIn(right, self.figure("views", limited, refused).help)

    def test_what_github_does_not_find_may_be_hidden(self):
        absent = repository()
        self.assertEqual(absent.absent, "")
        absent.row["gone"] = "2026-06-14"
        self.assertEqual(absent.absent, "not found on GitHub since 2026-06-14: deleted, or hidden from your sign-in")
        absent.row["private"] = 0
        self.assertEqual(absent.absent, "not found on GitHub since 2026-06-14: deleted")

    def test_a_past_that_is_too_long_is_said(self):  # G17
        busy = repository(issues=daily(3, 9000, TODAY))
        busy.too_many = {"issues"}
        found = self.figure("issues", busy)
        self.assertEqual(found.note, "since 13 Jun, the past is too long to be read")
        self.assertIn("tool-1: there are too many of them to read those of the past", found.help)

    def test_incomplete_period_is_said(self):
        self.assertEqual(self.figure("views", repository(views=daily(14, 3))).note, "14 of 30 days")
        self.assertIn("Complete days: 1 of 30.", self.figure("views", repository(views=daily(1, 3))).help)
        self.assertEqual(self.figure("views", repository(views=daily(29, 3))).note, "")
        self.assertEqual(self.figure("views", repository(born="2026-06-10", views=daily(5, 3))).note, "")

    def test_unknown_is_not_zero(self):  # F1
        for key in figures.METRICS:
            with self.subTest(key):
                self.assertEqual(self.figure(key, repository()).value, words.UNKNOWN)

    def test_totals(self):
        stars = {TODAY - timedelta(days=n): 100 - n for n in range(60)}
        tool, other = repository(stars=stars), repository(2, stars={TODAY: 5})
        self.assertEqual((self.figure("stars", tool).value, self.figure("stars", tool).change), ("100", "+30"))
        self.assertEqual(self.figure("stars", tool, other).value, "105")
        self.assertEqual(self.figure("stars", other).note, "since 15 Jun")


class Drawings(unittest.TestCase):
    def draw(self, key, *repositories, period="30", unit=None):
        return figures.drawing(list(repositories), key, period, TODAY, unit)

    def test_units_follow_the_length(self):
        tool = repository(views=daily(500, 1))
        units = [self.draw("views", tool, period=period).unit for period in figures.PERIODS]
        self.assertEqual(units[:2], ["day", "day"])
        self.assertIn(units[-1], ("week", "month"))
        years = self.draw("views", tool, period="all", unit="year")
        self.assertEqual(sum(bar.value for bar in years.bars), 500)

    def test_gap_is_a_gap(self):  # F15
        drawing = self.draw("views", repository(views=daily(30, 2, skip=range(5, 9))))
        self.assertEqual(drawing.gaps, [(TODAY - timedelta(days=8), TODAY - timedelta(days=5))])
        self.assertEqual([bar.value for bar in drawing.bars].count(None), 5)  # with today
        self.assertNotIn(0, [bar.value for bar in drawing.bars])

    def test_a_late_repository_makes_no_jump(self):  # G3
        old, late = repository(1, stars=daily(365, 10, TODAY)), repository(2, stars=daily(3, 5000, TODAY))
        drawing = self.draw("stars", old, late)
        self.assertEqual(set(drawing.line.values()), {5010})
        self.assertEqual(len(drawing.partial), 27)
        self.assertNotIn(TODAY, drawing.partial)
        gains = self.draw("stars", old, late, unit="day")
        self.assertEqual({bar.value for bar in gains.bars}, {0})
        self.assertEqual([bar.complete for bar in gains.bars], [False] * 28 + [True, False])
        views = self.draw("views", repository(1, views=daily(365, 10)), repository(2, views=daily(3, 5)))
        self.assertEqual([bar.complete for bar in views.bars[:3]], [False] * 3)
        self.assertEqual([bar.known for bar in views.bars[-4:]], [2, 2, 2, 0])

    def test_what_makes_the_number(self):
        """Of several repositories: what each one counts for, so that the parts always make the number."""
        clones = [repository(n, clones=daily(9, value)) for n, value in ((1, 27), (2, 0), (3, 57), (4, 27))]
        clones[3].series["clones"].pop(TODAY - timedelta(days=2))
        yesterday, before = TODAY - timedelta(days=1), TODAY - timedelta(days=2)
        drawing = self.draw("clones", *clones)
        self.assertEqual(
            drawing.detail(yesterday), [("tool-3", 57, True), ("tool-1", 27, True), ("tool-4", 27, True)], "no zeros"
        )
        self.assertEqual(drawing.detail(before), [("tool-3", 57, True), ("tool-1", 27, True)])
        self.assertEqual(drawing.detail(TODAY), [], "nothing is known yet")
        self.assertEqual(self.draw("clones", clones[0]).detail(yesterday), [], "it would be the number again")
        for unit in figures.UNITS:
            for key in ("clones", "cloners"):
                for one in clones:
                    one.series["cloners"] = one.series["clones"]
                drawing = self.draw(key, *clones, unit=unit)
                for bar in drawing.bars:
                    self.assertAlmostEqual(sum(n for _, n, _ in drawing.detail(bar.first)), bar.value or 0)

    def test_what_makes_a_total(self):
        lost = {TODAY - timedelta(days=n): 3 if n else 1 for n in range(20)}  # two were taken back today
        three = repository(1, stars=lost), repository(2, stars=daily(3, 5, TODAY)), repository(3)
        drawing = self.draw("stars", *three)
        self.assertEqual(drawing.detail(TODAY), [("tool-2", 5, True), ("tool-1", 1, True)])
        self.assertEqual(drawing.detail(TODAY - timedelta(days=9)), [("tool-2", 5, False), ("tool-1", 3, True)])
        for day, total in drawing.line.items():
            self.assertEqual(sum(n for _, n, _ in drawing.detail(day)), total)
        self.assertEqual(self.draw("stars", *three, unit="day").detail(TODAY), [("tool-1", -2, True)])
        self.assertEqual(self.draw("stars", three[0], three[2]).detail(TODAY), [("tool-1", 1, True)], "whose they are")

    def test_two_repositories_of_the_same_name(self):
        """What the list calls by their whole names has the same names here."""
        both = [repository(n, clones=daily(9, n)) for n in (1, 2)]
        both[0].name, both[1].name = "octo/tool", "other/tool"
        both[0].releases = [(TODAY, "v1")]
        drawing = self.draw("clones", *both)
        self.assertEqual(
            [name for name, _, _ in drawing.detail(TODAY - timedelta(days=1))], ["other/tool", "octo/tool"]
        )
        self.assertEqual(drawing.marks, [(TODAY, "octo/tool: v1")])
        self.assertEqual(self.draw("clones", both[0]).marks, [(TODAY, "v1")])

    def test_the_line_stops_at_the_period(self):  # G9
        issues = {TODAY - timedelta(days=n): 400 if n > 100 else 5 for n in range(300)}
        self.assertEqual(max(self.draw("issues", repository(issues=issues)).line.values()), 5)

    def test_gains_of_a_total(self):
        stars = {TODAY - timedelta(days=n): 100 - n for n in range(60)}
        self.assertEqual(self.draw("stars", repository(stars=stars)).line[TODAY], 100)
        gains = self.draw("stars", repository(stars=stars), unit="day")
        self.assertEqual({bar.value for bar in gains.bars}, {1})
        self.assertEqual(gains.title, "New stars")

    def test_why_it_is_empty(self):
        reason = "Only those who can push see it."
        self.assertEqual(self.draw("views", repository(no_traffic=reason)).empty, reason)
        refused = repository(2, no_traffic="Give the token the right.", yours=True)
        self.assertEqual(self.draw("views", repository(no_traffic=reason), refused).empty, "Give the token the right.")
        text = self.draw("stars", repository(no_traffic=reason)).empty
        self.assertTrue(text.startswith("Nothing is known yet"), text)
        self.assertNotIn("next", text, "it is also read while a collection is running")

    def test_curve(self):
        curve = figures.spark([repository(views=daily(10, 1))], "views", "30", TODAY, points=3)
        self.assertEqual([(part.value, part.complete) for part in curve], [(None, False), (1, True), (1, True)])
        several = [repository(1, stars=daily(60, 10, TODAY)), repository(2, stars=daily(10, 5000, TODAY))]
        curve = figures.spark(several, "stars", "30", TODAY, points=3)
        self.assertEqual([(part.value, part.complete) for part in curve], [(5010, False), (5010, False), (5010, True)])

    def test_health(self):
        self.assertIn("No day", figures.health([repository()], TODAY))
        self.assertIn("every day is known since 16 May", figures.health([repository(views=daily(30))], TODAY))
        text = figures.health([repository(views=daily(30, skip=range(3, 13)))], TODAY)
        self.assertIn("except 10 days in Jun 2026", text)
        both = [repository(views=daily(30)), repository(2, views=daily(30, skip=range(3, 5)))]
        self.assertIn(
            "except 2 days in Jun 2026", figures.health(both, TODAY), "what one knows does not hide the other"
        )
        both[1] = repository(2, views=daily(5))
        self.assertIn("since 16 May 2026, and for all the repositories since 10 Jun 2026", figures.health(both, TODAY))

    def test_days_left(self):
        for day, left in (("2026-06-14", None), ("2026-06-06", None), ("2026-06-05", 4), ("2026-01-01", 0)):
            with self.subTest(day):
                self.assertEqual(figures.days_left(f"{day}T09:00:00Z", TODAY), left)
        self.assertIsNone(figures.days_left(None, TODAY))


class Loaded(TestCase):
    def test_everything_from_an_invented_history(self):
        store = open_history()
        self.addCleanup(store.close)
        invented.fill(store, 5, 100, gap=(20, 30))
        settings = config.load()
        found = figures.load(store, settings)
        self.assertEqual(len(found), 4)  # the private one is not followed
        settings["private"] = True
        self.assertEqual(len(figures.load(store, settings)), 5)
        today = utc_now().date()
        self.assertEqual(len(figures.drawing(found, "views", "90", today).gaps), 1)
        self.assertIn(today - timedelta(days=1), found[0].provisional["views"])
        stars = [repository.series["stars"] for repository in found]
        self.assertTrue(all(len(series) >= 100 for series in stars), "the stars recovered fill the gap")


class Words(unittest.TestCase):
    def test_numbers(self):
        numbers = {None: "–", 0: "0", 6.14: "6.1", 99.96: "100", 1234: "1,234", 0.04: "0"}
        self.assertEqual({value: words.number(value) for value in numbers}, numbers)
        short = {9999: "9,999", 10_000: "10k", 15385: "15.4k", 123456: "123k", 999_499: "999k", 999_500: "1M"}
        short |= {1_006_400: "1.01M", 12_345_678: "12.3M", 2_000_000_000: "2B"}
        self.assertEqual({value: words.short(value) for value in short}, short)
        self.assertEqual([words.signed(n) for n in (3, -3, 0, None)], ["+3", "−3", "", ""])

    def test_evolution(self):
        cases = {(118, 100): "+18%", (50, 100): "−50%", (100, 100): "stable", (7, 2): "+5", (2, 2): ""}
        cases |= {(1099, 100): "+999%", (1100, 100): "×11", (2435, 100): "×24.4", (1_006_400, 5): "+1.01M"}
        self.assertEqual({case: words.evolution(*case) for case in cases}, cases)

    def test_dates(self):
        self.assertEqual(words.span(d("2026-05-28"), d("2026-06-03")), "28 May to 3 Jun 2026")
        self.assertEqual(words.span(d("2025-12-28"), d("2026-01-03")), "28 Dec 2025 to 3 Jan 2026")
        now = utc_now()
        cases = {5: "just now", 300: "5 min ago", 7200: "2 h ago", 86400: "1 day ago", 86400 * 90: "3 months ago"}
        for seconds, text in cases.items():
            self.assertEqual(words.ago(stamp(now - timedelta(seconds=seconds)), now), text)


class Scale(unittest.TestCase):
    def test_axis(self):
        for lowest, highest in ((0, 0), (0, 1), (0, 7), (0, 1234), (95, 105), (-5, 12), (-7, -2)):
            with self.subTest((lowest, highest)):
                ticks = scale.axis(lowest, highest)
                self.assertTrue(ticks[0] <= lowest and ticks[-1] >= highest and 2 <= len(ticks) <= 8, ticks)
                self.assertTrue(all(tick == int(tick) for tick in ticks), ticks)

    def test_colours_stay_readable(self):  # F15
        for background in ((1, 1, 1), (0.1, 0.1, 0.1), (0.96, 0.96, 0.96)):
            ink = (0, 0, 0) if background[0] > 0.5 else (1, 1, 1)
            for accent in ((0.21, 0.52, 0.89), (1, 1, 0.8), (0.1, 0.1, 0.2), background):
                with self.subTest((background, accent)):
                    colour = scale.readable(accent, background, ink)
                    self.assertGreaterEqual(scale.contrast(colour, background), 3)


if __name__ == "__main__":
    unittest.main()
