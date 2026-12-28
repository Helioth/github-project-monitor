"""The calculations on the history: gaps, totals, comparisons, weeks, months and years."""

import unittest
from datetime import timedelta

from helpers import d

from gpm import history

TODAY = d("2026-06-15")


def series(first, *values):
    """{day: value} from a first day; None is an unknown day."""
    return {d(first) + timedelta(days=n): value for n, value in enumerate(values) if value is not None}


class Stock(unittest.TestCase):
    def test_counts_win_and_events_fill_the_rest(self):
        born, until = d("2026-01-01"), d("2026-01-06")
        gained = {d("2026-01-02"): 5, d("2026-01-05"): 1}
        lost = {d("2026-01-03"): 1}
        counted = {d("2026-01-04"): 3}  # two stars were taken back, which no date tells
        found = history.stock(counted, gained, lost, born, until)
        self.assertEqual(list(found.values()), [0, 5, 4, 3, 4, 4])

    def test_days_without_count_are_unknown_when_the_past_was_not_recovered(self):
        found = history.stock({d("2026-01-01"): 7, d("2026-01-04"): 9})
        self.assertEqual(found, {d("2026-01-01"): 7, d("2026-01-04"): 9})

    def test_a_gap_after_the_recovered_past_is_unknown(self):
        found = history.stock({d("2026-01-05"): 9}, {}, {}, d("2026-01-01"), d("2026-01-02"))
        self.assertEqual(sorted(found), [d("2026-01-01"), d("2026-01-02"), d("2026-01-05")])

    def test_sum_of_repositories_keeps_the_last_value_of_the_missing_one(self):
        first, second = series("2026-01-01", 10, 11, 12), series("2026-01-01", 5, None, 6)
        self.assertEqual(list(history.added_stocks([first, second]).values()), [15, 16, 18])

    def test_change(self):
        stars = series("2026-05-01", *range(46))  # 45 on 15 June
        self.assertEqual(history.change(stars, d("2026-06-06"), TODAY), 10)
        self.assertEqual(history.change(stars, d("2026-01-01"), TODAY), 45)
        self.assertIsNone(history.change({}, d("2026-01-01"), TODAY))


class Periods(unittest.TestCase):
    def test_unknown_days_are_counted_as_unknown(self):
        found = history.total(series("2026-06-01", 1, None, 3), d("2026-06-01"), d("2026-06-03"))
        self.assertEqual((found.value, found.known, found.days), (4, 2, 3))

    def test_a_day_is_final_one_day_after_its_end(self):
        self.assertEqual(history.last_final_day("2026-06-15T08:00:00Z"), d("2026-06-13"))
        self.assertEqual(history.last_final_day("2026-06-15T00:00:00Z"), d("2026-06-13"))

    def test_comparison_leaves_the_provisional_days_out(self):
        views = series("2026-05-31", *[1] * 7, *[2] * 7, 0, 0)  # 31 May to 15 June
        found = history.compare(views, {d("2026-06-14"), d("2026-06-15")}, 7, d("2026-06-13"))
        self.assertEqual((found.now, found.before, found.last), (14, 7, d("2026-06-13")))
        self.assertIsNone(history.compare(views, {d("2026-06-13")}, 7, d("2026-06-13")))

    def test_no_comparison_with_too_many_unknown_days(self):
        ten = series("2026-05-27", *[1] * 10, *[2] * 10)
        self.assertIsNotNone(history.compare(ten, set(), 10, TODAY))
        del ten[d("2026-05-30")]
        self.assertIsNotNone(history.compare(ten, set(), 10, TODAY), "nine days in ten are enough")
        del ten[d("2026-05-31")]
        self.assertIsNone(history.compare(ten, set(), 10, TODAY))

    def test_comparison_with_the_time_before_the_creation(self):
        views = series("2026-06-01", *[2] * 15)
        self.assertIsNone(history.compare(views, set(), 15, TODAY))
        found = history.compare(views, set(), 15, TODAY, born=d("2026-06-01"))
        self.assertEqual((found.now, found.before), (30, 0))


class Buckets(unittest.TestCase):
    def test_weeks_months_and_years_are_cut_at_the_ends_of_the_period(self):
        first, last = d("2025-12-30"), d("2026-02-02")
        weeks = history.intervals(first, last, "week")
        self.assertEqual(weeks[0], (first, d("2026-01-04")))  # Monday to Sunday
        self.assertEqual(weeks[-1], (d("2026-02-02"), last))
        self.assertEqual(history.intervals(first, last, "month")[1], (d("2026-01-01"), d("2026-01-31")))
        self.assertEqual(history.intervals(first, last, "year"), [(first, d("2025-12-31")), (d("2026-01-01"), last)])
        for unit in history.UNITS:
            days = [day for start, end in history.intervals(first, last, unit) for day in history.days(start, end)]
            self.assertEqual(days, history.days(first, last))

    def test_an_unknown_day_is_not_zero(self):
        views = series("2026-06-01", 0, None, 5)
        found = history.flow_buckets(views, set(), d("2026-01-01"), d("2026-06-01"), d("2026-06-03"), "day")
        self.assertEqual([bucket.value for bucket in found], [0, None, 5])
        self.assertEqual([bucket.complete for bucket in found], [True, False, True])

    def test_incomplete_week(self):
        views = series("2026-06-01", 1, 1, 1, 1, 1, 1, 1, 2, None, 2, 2, 2, 2, 2)
        born, first, last = d("2026-01-01"), d("2026-06-01"), d("2026-06-14")
        found = history.flow_buckets(views, set(), born, first, last, "week")
        self.assertEqual([(b.value, b.complete) for b in found], [(7, True), (12, False)])
        found = history.flow_buckets(views, {last}, born, first, last, "week", averaged=True)
        self.assertEqual([(b.value, b.complete) for b in found], [(1, True), (2, False)])

    def test_nothing_is_missing_before_the_creation(self):
        views = series("2026-06-03", 4)
        found = history.flow_buckets(views, set(), d("2026-06-03"), d("2026-06-01"), d("2026-06-03"), "week")
        self.assertEqual([(b.value, b.complete) for b in found], [(4, True)])

    def test_gains(self):
        stars = series("2026-05-31", 10, 11, None, 15, 15)
        found = history.gain_buckets(stars, d("2025-01-01"), d("2026-06-01"), d("2026-06-04"), "day")
        self.assertEqual([b.value for b in found], [1, None, 4, 0])
        self.assertEqual([b.complete for b in found], [True, False, False, True])
        found = history.gain_buckets(stars, d("2025-01-01"), d("2026-06-01"), d("2026-06-04"), "month")
        self.assertEqual([(b.value, b.complete) for b in found], [(5, True)])

    def test_gains_since_the_creation(self):
        stars = series("2026-06-01", 2, 3)
        found = history.gain_buckets(stars, d("2026-06-01"), d("2026-05-30"), d("2026-06-02"), "day")
        self.assertEqual([(b.value, b.complete) for b in found], [(None, True), (None, True), (2, True), (1, True)])
        found = history.gain_buckets(stars, d("2020-01-01"), d("2026-05-30"), d("2026-06-02"), "day")
        self.assertEqual([b.value for b in found], [None, None, None, 1], "the first count is not a gain")

    def test_several_repositories(self):
        born, first, last = d("2026-01-01"), d("2026-06-01"), d("2026-06-03")
        one = history.flow_buckets(series("2026-06-01", 1, 2), set(), born, first, last, "day")
        two = history.flow_buckets(series("2026-06-02", 5), set(), last, first, last, "day")
        found = history.summed([one, two])
        self.assertEqual([(b.value, b.complete) for b in found], [(1, True), (2, True), (None, False)])

    def test_unknown_ranges(self):
        known = {d("2026-06-02"), d("2026-06-05")}
        found = history.unknown_ranges(known, d("2026-06-01"), d("2026-06-06"))
        self.assertEqual(
            [(a.day, b.day) for a, b in found],
            [(1, 1), (3, 4), (6, 6)],
        )

    def test_unit(self):
        self.assertEqual([history.default_unit(n) for n in (30, 90, 365, 800)], ["day", "day", "week", "month"])


if __name__ == "__main__":
    unittest.main()
