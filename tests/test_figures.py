"""What the window says of a history: figures, comparisons, charts, words, colours. No window is needed."""

import unittest
from datetime import timedelta

import invented
from helpers import TestCase, d

from gpm import config, figures, scale, words
from gpm.store import open_history, stamp, utc_now

TODAY = d("2026-06-15")


def repository(number=1, born="2025-01-01", no_traffic=None, **series):
    row = {"no_traffic": no_traffic, "gone": None}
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

    def test_views_are_added_and_visitors_are_not(self):  # F6, F7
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

    def test_no_comparison_with_what_is_unknown(self):  # F8
        recent = self.figure("views", repository(views=daily(40, 30)))
        self.assertEqual(recent.change, "")
        self.assertIn("Not enough data", recent.help)
        everything = self.figure("views", repository(views=daily(60, 30)), period="all")
        self.assertEqual((everything.value, everything.change), ("1,800", ""))

    def test_the_new_repositories_do_not_make_a_growth(self):
        old, new = repository(1, views=daily(80, 10)), repository(2, "2026-06-01", views=daily(14, 500))
        other = repository(3, views=daily(20, 700))  # older than what is known of it
        self.assertEqual(self.figure("views", new).change, "")
        both = self.figure("views", old, other)
        self.assertEqual(both.change, "stable")
        self.assertIn("1 of 2 repositories", both.help)

    def test_incomplete_period_is_said(self):
        self.assertEqual(self.figure("views", repository(views=daily(14, 3))).note, "14 of 30 days known")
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
        self.assertEqual(self.figure("stars", other).note, "known since 15 Jun")


class Drawings(unittest.TestCase):
    def draw(self, key, *repositories, period="30", unit=None):
        return figures.drawing(list(repositories), key, period, TODAY, unit)

    def test_units_follow_the_length(self):  # F9
        tool = repository(views=daily(500, 1))
        units = [self.draw("views", tool, period=period).unit for period in figures.PERIODS]
        self.assertEqual(units[:2], ["day", "day"])
        self.assertIn(units[-1], ("week", "month"))
        years = self.draw("views", tool, period="all", unit="year")
        self.assertEqual(sum(bar.value for bar in years.bars), 500)

    def test_gap_is_a_gap(self):  # F1
        drawing = self.draw("views", repository(views=daily(30, 2, skip=range(5, 9))))
        self.assertEqual(drawing.gaps, [(TODAY - timedelta(days=8), TODAY - timedelta(days=5))])
        self.assertEqual([bar.value for bar in drawing.bars].count(None), 5)  # with today
        self.assertNotIn(0, [bar.value for bar in drawing.bars])

    def test_gains_of_a_total(self):
        stars = {TODAY - timedelta(days=n): 100 - n for n in range(60)}
        self.assertEqual(self.draw("stars", repository(stars=stars)).line[TODAY], 100)
        gains = self.draw("stars", repository(stars=stars), unit="day")
        self.assertEqual({bar.value for bar in gains.bars}, {1})
        self.assertEqual(gains.title, "New stars")

    def test_why_it_is_empty(self):
        reason = "Only those who can push see it."
        self.assertEqual(self.draw("views", repository(no_traffic=reason)).empty, reason)
        self.assertIn("next collection", self.draw("stars", repository(no_traffic=reason)).empty)

    def test_curve(self):
        curve = figures.spark([repository(views=daily(10, 1))], "views", "30", TODAY, points=3)
        self.assertEqual(curve, [None, 1, 1])

    def test_health(self):
        self.assertIn("No day", figures.health([repository()], TODAY))
        self.assertIn("every day is known since 16 May", figures.health([repository(views=daily(30))], TODAY))
        text = figures.health([repository(views=daily(30, skip=range(3, 13)))], TODAY)
        self.assertIn("except 10 days in Jun 2026", text)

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
        short = {9999: "9,999", 15385: "15.4k", 123456: "123k", 12_345_678: "12.3M"}
        self.assertEqual({value: words.short(value) for value in short}, short)
        self.assertEqual([words.signed(n) for n in (3, -3, 0, None)], ["+3", "−3", "", ""])

    def test_evolution(self):
        cases = {(118, 100): "+18%", (50, 100): "−50%", (100, 100): "stable", (7, 2): "+5", (2, 2): ""}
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

    def test_colours_stay_readable(self):  # F27
        for background in ((1, 1, 1), (0.1, 0.1, 0.1), (0.96, 0.96, 0.96)):
            ink = (0, 0, 0) if background[0] > 0.5 else (1, 1, 1)
            for accent in ((0.21, 0.52, 0.89), (1, 1, 0.8), (0.1, 0.1, 0.2), background):
                with self.subTest((background, accent)):
                    colour = scale.readable(accent, background, ink)
                    self.assertGreaterEqual(scale.contrast(colour, background), 3)


if __name__ == "__main__":
    unittest.main()
