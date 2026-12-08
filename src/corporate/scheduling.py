# -*- coding: utf-8 -*-
"""Send-window logic for the corporate campaign, with a configurable set of days.

The university campaign sends on Tuesday and Thursday, 7:30-9:30 AM in the
RECIPIENT's own timezone, and `src/schedule/scheduling.py` hard-codes that pair
because it is a deliberate choice, not a parameter: two fixed days make the
cadence predictable and the sent-log easy to read.

Corporate outreach wants a wider window - a hiring manager's Wednesday morning
is no worse than their Tuesday - so this module takes the days and the times
from config instead. It does NOT modify the university module: `resolve_zone`
is imported from it unchanged, so both campaigns resolve and validate
timezones identically, and a bad zone still fails loudly rather than being
guessed at.

Everything here is the same stateless "is right now inside the window?" check,
so a corporate batch is still safe to run every N minutes from cron without a
long-running process.
"""
import sys
from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schedule.scheduling import resolve_zone  # noqa: E402  (reused unchanged)

# datetime.weekday(): Monday=0 ... Sunday=6
WEEKDAY_NUMBERS = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "weds": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Used when the config says nothing: the university pair plus Wednesday.
DEFAULT_DAYS = (1, 2, 3)
DEFAULT_START = time(7, 30)
DEFAULT_END = time(9, 30)

MAX_LOOKAHEAD_DAYS = 14


def parse_days(value) -> tuple:
    """["tue","wed","thu"] -> (1, 2, 3).

    Raises ValueError on an unknown day name rather than silently dropping it -
    a typo'd "thrusday" that quietly removed a send day would be invisible
    until someone noticed a third of the batch never went out.
    """
    if value is None:
        return DEFAULT_DAYS
    if isinstance(value, (str, int)):
        value = [value]
    if not value:
        raise ValueError("send window has no days - nothing could ever send")

    out = []
    for item in value:
        if isinstance(item, int):
            if not 0 <= item <= 6:
                raise ValueError(f"weekday number out of range: {item!r}")
            num = item
        else:
            key = str(item).strip().lower()
            if key not in WEEKDAY_NUMBERS:
                raise ValueError(
                    f"unknown weekday {item!r} - use names like "
                    "'tue', 'wed', 'thu'"
                )
            num = WEEKDAY_NUMBERS[key]
        if num not in out:
            out.append(num)
    return tuple(sorted(out))


def parse_clock(value, default: time) -> time:
    """"07:30" -> time(7, 30). Accepts "7:30" and "07:30:00" too."""
    if value is None or value == "":
        return default
    if isinstance(value, time):
        return value
    text = str(value).strip()
    parts = text.split(":")
    if not 2 <= len(parts) <= 3:
        raise ValueError(f"cannot read a time from {value!r} - expected HH:MM")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        raise ValueError(f"cannot read a time from {value!r} - expected HH:MM")
    hh, mm = nums[0], nums[1]
    ss = nums[2] if len(nums) == 3 else 0
    if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
        raise ValueError(f"time out of range: {value!r}")
    return time(hh, mm, ss)


def window_from_config(cfg: dict) -> dict:
    """Read the `send_window` block out of corporate_config.yaml.

    Absent block -> the defaults above, so an older config keeps working.
    """
    block = (cfg or {}).get("send_window") or {}
    days = parse_days(block.get("days"))
    start = parse_clock(block.get("start"), DEFAULT_START)
    end = parse_clock(block.get("end"), DEFAULT_END)
    if start > end:
        raise ValueError(
            f"send window starts after it ends: {start} > {end}"
        )
    return {"days": days, "start": start, "end": end}


def describe_window(window: dict) -> str:
    days = "/".join(WEEKDAY_LABELS[d] for d in window["days"])
    return f"{days} {window['start'].strftime('%H:%M')}-{window['end'].strftime('%H:%M')} local"


def is_allowed_local_time(local_dt: datetime, window: dict) -> bool:
    """True if an already-localized datetime falls inside the window."""
    if local_dt.weekday() not in window["days"]:
        return False
    return window["start"] <= local_dt.time() <= window["end"]


def is_due_now(tz_name: str, window: dict, now_utc: datetime = None) -> bool:
    """True if right now, in the recipient's own timezone, we are in the window."""
    if now_utc is None:
        now_utc = datetime.now(dt_timezone.utc)
    elif now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt_timezone.utc)
    local_dt = now_utc.astimezone(resolve_zone(tz_name))
    return is_allowed_local_time(local_dt, window)


def next_window_start(tz_name: str, window: dict, after: datetime = None) -> datetime:
    """The next window opening in the recipient's local time, strictly after `after`."""
    zone = resolve_zone(tz_name)
    if after is None:
        after = datetime.now(dt_timezone.utc)
    elif after.tzinfo is None:
        after = after.replace(tzinfo=dt_timezone.utc)

    ref = after.astimezone(zone)
    day = ref.date()
    for _ in range(MAX_LOOKAHEAD_DAYS):
        if day.weekday() in window["days"]:
            candidate = datetime.combine(day, window["start"], tzinfo=zone)
            if candidate > ref:
                return candidate
        day += timedelta(days=1)
    raise RuntimeError(
        f"no window within {MAX_LOOKAHEAD_DAYS} days for {tz_name!r} "
        f"({describe_window(window)}) - this should never happen"
    )
