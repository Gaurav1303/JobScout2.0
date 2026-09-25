"""Schedules as standard five-field cron, with helpers for the common cases.

APScheduler 3 numbers weekdays from Monday = 0, unlike cron (Sunday = 0), so
``cron_trigger`` rewrites weekday numbers as names before handing them over:
"0 9 * * 1-5" means weekdays at 9:00, as in any crontab.
"""

from __future__ import annotations

import re
from datetime import tzinfo

from apscheduler.triggers.cron import CronTrigger

_DAY_NAMES = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def daily(hour: int, minute: int = 0) -> str:
    return f"{minute} {hour} * * *"


def weekdays(hour: int, minute: int = 0) -> str:
    return f"{minute} {hour} * * 1-5"


def every_hours(hours: int, minute: int = 0) -> str:
    if not 1 <= hours <= 23:
        raise ValueError("hours must be between 1 and 23")
    return f"{minute} */{hours} * * *"


def _weekday_field(field: str) -> str:
    """Standard cron weekdays ("1-5", "0,6", "*/2") -> names APScheduler reads correctly."""
    if field == "*" or re.fullmatch(r"[a-z,\-*/]+", field.lower()):
        return field.lower()
    days: list[int] = []
    for part in field.split(","):
        base, _, step = part.partition("/")
        stride = int(step) if step else 1
        if base == "*":
            start, end = 0, 6
        elif "-" in base:
            start, end = (int(x) for x in base.split("-", 1))
        else:
            start = end = int(base)
        if not (0 <= start <= 7 and 0 <= end <= 7 and start <= end):
            raise ValueError(f"bad day-of-week field {field!r}")
        days.extend(range(start, end + 1, stride))
    names = dict.fromkeys(_DAY_NAMES[d % 7] for d in days)
    return ",".join(names)


def cron_trigger(expr: str, tz: tzinfo | str | None = None) -> CronTrigger:
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"a schedule needs five cron fields (minute hour day month weekday), got {expr!r}")
    minute, hour, day, month, weekday = fields
    return CronTrigger(minute=minute, hour=hour, day=day, month=month, day_of_week=_weekday_field(weekday), timezone=tz)


def validate(expr: str) -> str | None:
    """None if ``expr`` is a usable schedule, else what's wrong with it."""
    try:
        cron_trigger(expr, "UTC")
    except (ValueError, TypeError) as exc:
        return str(exc)
    return None


def describe(expr: str) -> str:
    """Plain words for the common shapes; the cron text otherwise."""
    if not expr:
        return "not scheduled"
    fields = expr.split()
    if len(fields) != 5:
        return expr
    minute, hour, day, month, weekday = fields
    if minute.isdigit() and hour.isdigit() and day == month == "*":
        at = f"{int(hour):02d}:{int(minute):02d}"
        if weekday == "*":
            return f"every day at {at}"
        if weekday in ("1-5", "mon-fri"):
            return f"weekdays at {at}"
    if minute.isdigit() and hour.startswith("*/") and day == month == weekday == "*":
        return f"every {hour[2:]} hours"
    return expr
