"""The calculations on the history: gaps, totals, comparisons, weeks, months and years."""

import unittest
from datetime import timedelta

from helpers import d

from gpm import history

TODAY = d("2026-06-15")
LONG_AGO = d("2020-01-01")


def series(first, *values):
    """{day: value} from a first day; None is an unknown day."""
    return {d(first) + timedelta(days=n): value for n, value in enumerate(values) if value is not None}


class Stock(unittest.TestCase):
    def test_dated_total(self):
        found = history.dated_total(
            {d("2026-01-02"): 5, d("2026-01-05"): 1}, {d("2026-01-03"): 1}, d("2026-01-01"), d("2026-01-06")
        )
        self.assertEqual(list(found.values()), [0, 5, 4, 4, 5, 5])

    def test_what_is_dated_before_the_creation_counts_from_the_first_day(self):  # G2
        born, until = d("2026-01-10"), d("2026-01-12")
        self.assertEqual(list(history.dated_total({d("2026-01-09"): 208}, {}, born, until).values()), [208] * 3)
        opened, closed = {d("2025-11-01"): 6}, {d("2026-01-11"): 4}
        self.assertEqual(list(history.dated_total(opened, closed, born, until).values()), [6, 2, 2])

    def test_counts_win_and_events_fill_the_rest(self):
        dated = series("2026-01-01", 0, 5, 4, 4, 5, 5)
        found = history.stock({d("2026-01-04"): 4}, dated)
        self.assertEqual(list(found.values()), [0, 5, 4, 4, 5, 5])

    def test_what_has_no_date_is_never_a_sudden_gain(self):
        dated = series("2026-01-01", 0, 5, 5, 5, 6)
        found = history.stock({d("2026-01-04"): 7}, dated)  # two forks of forks
        self.assertEqual(list(found.values()), [2, 7, 7, 7, 8])
        found = history.stock({d("2026-01-04"): 3}, dated)  # two stars were taken back
        self.assertEqual(list(found.values()), [0, 3, 3, 3, 4])

    def test_one_closed_before_the_count_and_one_opened_after_it(self):
        dated, closed = series("2026-01-01", 0, 1, 1), {d("2026-01-03"): 1}  # closed at 6:00, another opened at 13:00
        self.assertEqual(list(history.stock({d("2026-01-03"): 0}, dated, closed).values()), [0, 1, 0])

    def test_days_without_count_are_unknown_when_the_past_was_not_recovered(self):
        found = history.stock({d("2026-01-01"): 7, d("2026-01-04"): 9})
        self.assertEqual(found, {d("2026-01-01"): 7, d("2026-01-04"): 9})

    def test_a_gap_after_the_recovered_past_is_unknown(self):
        found = history.stock({d("2026-01-05"): 9}, series("2026-01-01", 0, 0))
        self.assertEqual(sorted(found), [d("2026-01-01"), d("2026-01-02"), d("2026-01-05")])

    def test_sum_of_repositories_keeps_the_last_value_of_the_missing_one(self):
        first, second = series("2026-01-01", 10, 11, 12), series("2026-01-01", 5, None, 6)
        sums, known, parts = history.added([(first, d("2025-01-01")), (second, d("2025-01-01"))])
        self.assertEqual((list(sums.values()), list(known.values())), ([15, 16, 18], [2, 1, 2]))
        self.assertEqual(parts[d("2026-01-02")], ((11, True), (5, False)))  # what the second one counts for
        self.assertEqual(parts[d("2026-01-03")], ((12, True), (6, True)))

    def test_a_repository_that_arrives_late_is_not_a_gain(self):  # G3
        old, late = series("2026-06-01", *[10] * 10), series("2026-06-08", 5000, 5000, 5000)
        sums, known, _ = history.added([(old, d("2025-01-01")), (late, d("2025-01-01"))])
        self.assertEqual(set(sums.values()), {5010})
        self.assertEqual(list(known.values()), [1] * 7 + [2] * 3)
        new = series("2026-06-08", 3, 4, 4)  # created that day: its three stars are a gain
        sums, known, _ = history.added([(old, d("2025-01-01")), (new, d("2026-06-08"))])
        self.assertEqual((list(sums.values()), set(known.values())), ([10] * 7 + [13, 14, 14], {2}))

    def test_change(self):
        stars, born = series("2026-05-01", *range(46)), d("2025-01-01")  # 45 on 15 June
        self.assertEqual(history.change(stars, born, d("2026-06-06"), TODAY), 10)
        self.assertEqual(history.change(stars, born, d("2026-01-01"), TODAY), 45)
        self.assertIsNone(history.change({}, born, d("2026-01-01"), TODAY))
        late = series("2026-06-14", 5000, 5001)
        self.assertEqual(history.change(late, born, d("2026-06-01"), TODAY), 1, "the first total is not a gain")
        self.assertEqual(history.change(late, d("2026-06-14"), d("2026-06-01"), TODAY), 5001, "except at the creation")


class Periods(unittest.TestCase):
    def test_unknown_days_are_counted_as_unknown(self):
        found = history.total(series("2026-06-01", 1, None, 3), d("2026-06-01"), d("2026-06-03"))
        self.assertEqual((found.value, found.known, found.days), (4, 2, 3))

    def test_a_day_is_final_one_day_after_its_end(self):
        self.assertEqual(history.last_final_day("2026-06-15T08:00:00Z"), d("2026-06-13"))
        self.assertEqual(history.last_final_day("2026-06-15T00:00:00Z"), d("2026-06-13"))

    def test_comparison_leaves_the_provisional_days_out(self):
        views = series("2026-05-31", *[1] * 7, *[2] * 7, 0, 0)  # 31 May to 15 June
        found = history.compare(views, {d("2026-06-14"), d("2026-06-15")}, 7, d("2026-06-13"), LONG_AGO)
        self.assertEqual(found, (14, 7))
        self.assertIsNone(history.compare(views, {d("2026-06-13")}, 7, d("2026-06-13"), LONG_AGO))

    def test_no_comparison_with_too_many_unknown_days(self):
        ten = series("2026-05-27", *[1] * 10, *[2] * 10)
        self.assertIsNotNone(history.compare(ten, set(), 10, TODAY, LONG_AGO))
        del ten[d("2026-05-30")]
        self.assertIsNotNone(history.compare(ten, set(), 10, TODAY, LONG_AGO), "nine days in ten are enough")
        del ten[d("2026-05-31")]
        self.assertIsNone(history.compare(ten, set(), 10, TODAY, LONG_AGO))

    def test_comparison_with_the_time_before_the_creation(self):
        views = series("2026-06-01", *[2] * 15)
        self.assertIsNone(history.compare(views, set(), 15, TODAY, LONG_AGO))
        self.assertEqual(history.compare(views, set(), 15, TODAY, d("2026-06-01")), (30, 0))


class Buckets(unittest.TestCase):
    def test_weeks_months_and_years_are_cut_at_the_ends_of_the_period(self):
        first, last = d("2025-12-30"), d("2026-02-02")
        weeks = history.intervals(first, last, "week")
        self.assertEqual(weeks[0], (first, d("2026-01-04"), False))  # Monday to Sunday
        self.assertEqual(weeks[1], (d("2026-01-05"), d("2026-01-11"), True))
        self.assertEqual(weeks[-1], (d("2026-02-02"), last, False))
        self.assertEqual(history.intervals(first, last, "month")[1], (d("2026-01-01"), d("2026-01-31"), True))
        self.assertEqual(
            history.intervals(first, last, "year"), [(first, d("2025-12-31"), False), (d("2026-01-01"), last, False)]
        )
        for unit in history.UNITS:
            days = [day for start, end, _ in history.intervals(first, last, unit) for day in history.days(start, end)]
            self.assertEqual(days, history.days(first, last))

    def test_a_week_cut_by_the_start_of_the_period_is_not_whole(self):  # G10
        views = series("2026-05-01", *[10] * 51)
        found = history.flow_buckets(views, set(), d("2026-01-01"), d("2026-06-07"), d("2026-06-20"), "week")
        self.assertEqual([(b.value, b.complete) for b in found], [(10, False), (70, True), (60, False)])
        found = history.flow_buckets(views, set(), d("2026-06-07"), d("2026-06-07"), d("2026-06-20"), "week")
        self.assertEqual([b.complete for b in found], [False, True, False], "one day beside seven, even if born then")

    def test_an_unknown_day_is_not_zero(self):
        views = series("2026-06-01", 0, None, 5)
        found = history.flow_buckets(views, set(), d("2026-01-01"), d("2026-06-01"), d("2026-06-03"), "day")
        self.assertEqual([bucket.value for bucket in found], [0, None, 5])
        self.assertEqual([bucket.complete for bucket in found], [True, False, False], "the last day is not over")

    def test_incomplete_week(self):
        views = series("2026-06-01", 1, 1, 1, 1, 1, 1, 1, 2, None, 2, 2, 2, 2, 2)
        born, first, last = d("2026-01-01"), d("2026-06-01"), d("2026-06-14")
        found = history.flow_buckets(views, set(), born, first, last, "week")
        self.assertEqual([(b.value, b.complete) for b in found], [(7, True), (12, False)])
        found = history.flow_buckets(views, {last}, born, first, last, "week", averaged=True)
        self.assertEqual([(b.value, b.complete) for b in found], [(1, True), (2, False)])

    def test_nothing_is_missing_before_the_creation(self):
        views = series("2026-06-03", 4)
        found = history.flow_buckets(views, set(), d("2026-06-03"), d("2026-05-28"), d("2026-06-08"), "week")
        self.assertEqual([(b.value, b.complete) for b in found], [(None, False), (4, False), (None, False)])
        self.assertEqual([b.known for b in found], [1, 1, 0], "nothing is missing before it existed")
        views |= series("2026-06-04", 1, 1, 1, 1)
        found = history.flow_buckets(views, set(), d("2026-06-03"), d("2026-05-28"), d("2026-06-08"), "week")
        self.assertEqual([(b.value, b.complete) for b in found], [(None, False), (8, True), (None, False)])

    def test_gains(self):
        stars = series("2026-05-31", 10, 11, None, 15, 15)
        found = history.gain_buckets(stars, d("2025-01-01"), d("2026-06-01"), d("2026-06-04"), "day")
        self.assertEqual([b.value for b in found], [1, None, 4, 0])
        self.assertEqual([b.complete for b in found], [True, False, False, False])
        found = history.gain_buckets(stars, d("2025-01-01"), d("2026-06-01"), d("2026-06-04"), "month")
        self.assertEqual([(b.value, b.complete) for b in found], [(5, False)])

    def test_gains_since_the_creation(self):
        stars = series("2026-06-01", 2, 3)
        found = history.gain_buckets(stars, d("2026-06-01"), d("2026-05-30"), d("2026-06-02"), "day")
        self.assertEqual([(b.value, b.complete) for b in found], [(None, True), (None, True), (2, True), (1, False)])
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
