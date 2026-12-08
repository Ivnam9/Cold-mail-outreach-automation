# -*- coding: utf-8 -*-
"""Tests for the corporate send window (src/corporate/scheduling.py).

The corporate campaign may send on more days than the university one. Two things
have to hold at once, and both are tested here:

  1. Corporate sends on Tuesday, Wednesday and Thursday mornings (and on whatever
     else `send_window` in corporate_config.yaml names).
  2. The university campaign is UNCHANGED - it still refuses Wednesday. Widening
     one campaign must not quietly widen the other, so the last test in this file
     asserts the university module's behaviour directly.

A bad day name must raise rather than be dropped: a config typo that silently
removed a send day would show up only as a third of the batch never going out.

No network, no SMTP, no real addresses. Every "now" is passed in explicitly, so
these tests give the same answer whatever day they are run on.

Run with: python -m unittest discover -s tests
"""
import sys
import unittest
from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone
from pathlib import Path

import yaml
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from corporate.scheduling import (  # noqa: E402
    DEFAULT_DAYS,
    describe_window,
    is_allowed_local_time,
    is_due_now,
    next_window_start,
    parse_clock,
    parse_days,
    window_from_config,
)
from corporate.send_batch import build_queue  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent

# December 2026: 7th is a Monday, so 8th Tue, 9th Wed, 10th Thu, 11th Fri,
# 12th Sat, 13th Sun. Fixed dates keep these tests independent of today.
MON, TUE, WED, THU, FRI, SAT, SUN = 7, 8, 9, 10, 11, 12, 13


def utc(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=dt_timezone.utc)


def ist(day, hour, minute=0):
    """A December-2026 moment given in IST, returned as UTC (IST = UTC+5:30)."""
    total = hour * 60 + minute - (5 * 60 + 30)
    return utc(2026, 12, day, 0, 0) + timedelta(minutes=total)


class TestParseDays(unittest.TestCase):
    def test_names_become_weekday_numbers(self):
        self.assertEqual(parse_days(["tue", "wed", "thu"]), (1, 2, 3))

    def test_long_and_short_forms_both_work(self):
        self.assertEqual(parse_days(["Tuesday", "WED", "thurs"]), (1, 2, 3))

    def test_order_is_normalized_and_duplicates_collapse(self):
        self.assertEqual(parse_days(["thu", "tue", "thu", "wed"]), (1, 2, 3))

    def test_single_value_need_not_be_a_list(self):
        self.assertEqual(parse_days("wed"), (2,))

    def test_absent_value_gives_the_default_three_days(self):
        self.assertEqual(parse_days(None), DEFAULT_DAYS)
        self.assertEqual(DEFAULT_DAYS, (1, 2, 3))

    def test_unknown_day_raises_rather_than_being_dropped(self):
        # A typo must not silently shrink the window.
        with self.assertRaises(ValueError) as ctx:
            parse_days(["tue", "thrusday"])
        self.assertIn("thrusday", str(ctx.exception))

    def test_empty_list_raises(self):
        with self.assertRaises(ValueError):
            parse_days([])

    def test_out_of_range_number_raises(self):
        with self.assertRaises(ValueError):
            parse_days([7])


class TestParseClock(unittest.TestCase):
    def test_hh_mm(self):
        self.assertEqual(parse_clock("07:30", time(0, 0)), time(7, 30))

    def test_single_digit_hour(self):
        self.assertEqual(parse_clock("7:30", time(0, 0)), time(7, 30))

    def test_with_seconds(self):
        self.assertEqual(parse_clock("09:30:15", time(0, 0)), time(9, 30, 15))

    def test_absent_falls_back_to_default(self):
        self.assertEqual(parse_clock(None, time(7, 30)), time(7, 30))
        self.assertEqual(parse_clock("", time(9, 30)), time(9, 30))

    def test_garbage_raises(self):
        for bad in ["half past seven", "0730", "25:00", "07:61"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_clock(bad, time(7, 30))


class TestWindowFromConfig(unittest.TestCase):
    def test_reads_the_block(self):
        window = window_from_config(
            {"send_window": {"days": ["mon", "fri"], "start": "10:00", "end": "11:00"}}
        )
        self.assertEqual(window["days"], (0, 4))
        self.assertEqual(window["start"], time(10, 0))
        self.assertEqual(window["end"], time(11, 0))

    def test_absent_block_gives_defaults(self):
        for cfg in [{}, None, {"sender": {"name": "Someone"}}]:
            with self.subTest(cfg=cfg):
                window = window_from_config(cfg)
                self.assertEqual(window["days"], (1, 2, 3))
                self.assertEqual(window["start"], time(7, 30))
                self.assertEqual(window["end"], time(9, 30))

    def test_partial_block_fills_the_rest_from_defaults(self):
        window = window_from_config({"send_window": {"days": ["wed"]}})
        self.assertEqual(window["days"], (2,))
        self.assertEqual(window["start"], time(7, 30))

    def test_backwards_window_raises(self):
        with self.assertRaises(ValueError):
            window_from_config({"send_window": {"start": "09:30", "end": "07:30"}})

    def test_describe_is_readable(self):
        self.assertEqual(
            describe_window(window_from_config({})),
            "Tue/Wed/Thu 07:30-09:30 local",
        )


class TestIsDueNow(unittest.TestCase):
    """The behaviour the user actually asked for: Wednesday mornings now send."""

    def setUp(self):
        self.window = window_from_config({})

    def test_wednesday_morning_is_now_due(self):
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=ist(WED, 8, 30)))

    def test_tuesday_and_thursday_still_due(self):
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=ist(TUE, 8, 30)))
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=ist(THU, 8, 30)))

    def test_monday_friday_and_weekend_are_not_due(self):
        for day in (MON, FRI, SAT, SUN):
            with self.subTest(day=day):
                self.assertFalse(
                    is_due_now("Asia/Kolkata", self.window, now_utc=ist(day, 8, 30))
                )

    def test_right_day_wrong_hour_is_not_due(self):
        for hour, minute in [(6, 0), (7, 29), (9, 31), (14, 0), (23, 0)]:
            with self.subTest(hour=hour, minute=minute):
                self.assertFalse(
                    is_due_now("Asia/Kolkata", self.window,
                               now_utc=ist(WED, hour, minute))
                )

    def test_window_edges_are_inclusive(self):
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=ist(WED, 7, 30)))
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=ist(WED, 9, 30)))

    def test_the_window_is_local_to_the_recipient(self):
        # 03:00 UTC on Wednesday is 08:30 in Kolkata but 22:00 Tuesday in New York.
        moment = utc(2026, 12, WED, 3, 0)
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=moment))
        self.assertFalse(is_due_now("America/New_York", self.window, now_utc=moment))

    def test_a_custom_window_is_honoured(self):
        window = window_from_config(
            {"send_window": {"days": ["fri"], "start": "17:00", "end": "18:00"}}
        )
        self.assertTrue(is_due_now("Asia/Kolkata", window, now_utc=ist(FRI, 17, 30)))
        self.assertFalse(is_due_now("Asia/Kolkata", window, now_utc=ist(WED, 8, 30)))

    def test_naive_now_is_treated_as_utc(self):
        naive = datetime(2026, 12, WED, 3, 0)
        self.assertTrue(is_due_now("Asia/Kolkata", self.window, now_utc=naive))

    def test_unknown_timezone_raises(self):
        with self.assertRaises(ValueError):
            is_due_now("Mars/Olympus_Mons", self.window, now_utc=ist(WED, 8, 30))

    def test_is_allowed_local_time_on_a_localized_datetime(self):
        zone = ZoneInfo("Asia/Kolkata")
        self.assertTrue(
            is_allowed_local_time(
                datetime(2026, 12, WED, 8, 30, tzinfo=zone), self.window)
        )
        self.assertFalse(
            is_allowed_local_time(
                datetime(2026, 12, FRI, 8, 30, tzinfo=zone), self.window)
        )


class TestNextWindowStart(unittest.TestCase):
    def setUp(self):
        self.window = window_from_config({})

    def test_from_monday_the_next_opening_is_tuesday(self):
        nxt = next_window_start("Asia/Kolkata", self.window, after=ist(MON, 12, 0))
        self.assertEqual((nxt.day, nxt.hour, nxt.minute), (TUE, 7, 30))

    def test_from_tuesday_afternoon_the_next_opening_is_wednesday(self):
        # Before Wednesday was added this answered Thursday.
        nxt = next_window_start("Asia/Kolkata", self.window, after=ist(TUE, 14, 0))
        self.assertEqual((nxt.day, nxt.hour, nxt.minute), (WED, 7, 30))

    def test_from_friday_it_wraps_to_the_following_tuesday(self):
        nxt = next_window_start("Asia/Kolkata", self.window, after=ist(FRI, 9, 0))
        self.assertEqual((nxt.day, nxt.hour, nxt.minute), (15, 7, 30))  # Tue 15 Dec

    def test_inside_the_window_it_returns_a_later_moment(self):
        after = ist(WED, 8, 0)
        nxt = next_window_start("Asia/Kolkata", self.window, after=after)
        self.assertGreater(nxt, after.astimezone(nxt.tzinfo))

    def test_result_is_always_on_an_allowed_day(self):
        for day in (MON, TUE, WED, THU, FRI, SAT, SUN):
            with self.subTest(day=day):
                nxt = next_window_start(
                    "Asia/Kolkata", self.window, after=ist(day, 11, 0))
                self.assertIn(nxt.weekday(), self.window["days"])
                self.assertEqual(nxt.time(), time(7, 30))


class TestShippedConfigs(unittest.TestCase):
    """The committed example config must parse, and say Tue/Wed/Thu."""

    def test_example_config_window_parses(self):
        path = REPO_ROOT / "config.corporate.example.yaml"
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        window = window_from_config(cfg)
        self.assertEqual(describe_window(window), "Tue/Wed/Thu 07:30-09:30 local")


class TestCorporateQueue(unittest.TestCase):
    """build_queue is what decides whether a row leaves the machine."""

    def setUp(self):
        self.window = window_from_config({})
        self.row = {
            "send": "yes",
            "name": "A Person",
            "email": "person@example.com",
            "subject": "Internship Opportunities | Example Team | Example Institute",
            "email_body": "Body text.",
            "resume_path": "./resumes/common_resume.pdf",
            "timezone": "Asia/Kolkata",
        }

    def queue(self, rows, already=None, now=None):
        return build_queue(rows, already or set(), self.window, now_utc=now)

    def test_a_due_row_is_queued_on_wednesday(self):
        q, skipped = self.queue([self.row], now=ist(WED, 8, 30))
        self.assertEqual(len(q), 1)
        self.assertEqual(skipped, [])

    def test_the_same_row_is_held_on_friday(self):
        q, skipped = self.queue([self.row], now=ist(FRI, 8, 30))
        self.assertEqual(q, [])
        self.assertEqual(len(skipped), 1)
        self.assertIn("outside", skipped[0][1])

    def test_send_no_is_never_queued_even_inside_the_window(self):
        row = dict(self.row, send="no")
        q, skipped = self.queue([row], now=ist(WED, 8, 30))
        self.assertEqual(q, [])
        self.assertEqual(skipped[0][1], "send != yes")

    def test_an_already_sent_address_is_not_queued_again(self):
        q, skipped = self.queue(
            [self.row], already={"person@example.com"}, now=ist(WED, 8, 30))
        self.assertEqual(q, [])
        self.assertEqual(skipped[0][1], "already sent")

    def test_a_row_missing_a_body_is_not_queued(self):
        row = dict(self.row, email_body="")
        q, skipped = self.queue([row], now=ist(WED, 8, 30))
        self.assertEqual(q, [])
        self.assertIn("missing", skipped[0][1])

    def test_a_row_without_a_timezone_is_held_not_guessed(self):
        row = dict(self.row, timezone="")
        q, skipped = self.queue([row], now=ist(WED, 8, 30))
        self.assertEqual(q, [])
        self.assertIn("missing timezone", skipped[0][1])

    def test_a_bad_timezone_is_reported_not_raised(self):
        row = dict(self.row, timezone="Mars/Olympus_Mons")
        q, skipped = self.queue([row], now=ist(WED, 8, 30))
        self.assertEqual(q, [])
        self.assertIn("invalid timezone", skipped[0][1])


class TestUniversityWindowUnchanged(unittest.TestCase):
    """The whole point of a separate module: the professor campaign is untouched.

    If someone later 'simplifies' things by pointing the university sender at the
    corporate window, these assertions fail.
    """

    def test_university_still_refuses_wednesday(self):
        from schedule.scheduling import ALLOWED_WEEKDAYS
        from schedule.scheduling import is_due_now as university_is_due_now

        self.assertEqual(tuple(ALLOWED_WEEKDAYS), (1, 3))  # Tue, Thu only
        self.assertFalse(university_is_due_now("Asia/Kolkata", now_utc=ist(WED, 8, 30)))
        self.assertTrue(university_is_due_now("Asia/Kolkata", now_utc=ist(TUE, 8, 30)))
        self.assertTrue(university_is_due_now("Asia/Kolkata", now_utc=ist(THU, 8, 30)))

    def test_the_two_campaigns_disagree_about_wednesday_on_purpose(self):
        from schedule.scheduling import is_due_now as university_is_due_now

        moment = ist(WED, 8, 30)
        self.assertFalse(university_is_due_now("Asia/Kolkata", now_utc=moment))
        self.assertTrue(is_due_now("Asia/Kolkata", window_from_config({}), now_utc=moment))


if __name__ == "__main__":
    unittest.main(verbosity=2)
