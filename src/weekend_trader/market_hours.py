"""CME Globex session calendar helpers (Sunday 18:00 ET open -> Friday 17:00 ET close)."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

ET_TZ = ZoneInfo("America/New_York")
GLOBEX_OPEN = time(18, 0)
GLOBEX_HALT = time(17, 0)


def to_et(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ)


def is_globex_open(now: datetime) -> bool:
    """True when CME Globex is trading (ignores exchange holidays)."""
    et = to_et(now)
    wd = et.weekday()  # Mon=0 .. Sun=6
    t = et.time()
    if wd == 5:  # Saturday
        return False
    if wd == 6:  # Sunday
        return t >= GLOBEX_OPEN
    if wd == 4:  # Friday
        return t < GLOBEX_HALT
    # Mon-Thu: closed during 17:00-18:00 daily maintenance
    return not (GLOBEX_HALT <= t < GLOBEX_OPEN)


def next_globex_open(now: datetime) -> datetime:
    et = to_et(now)
    if is_globex_open(et):
        return et
    wd = et.weekday()
    if wd == 4:  # Friday after 17:00 -> Sunday 18:00
        d = et.date() + timedelta(days=2)
    elif wd == 5:  # Saturday -> Sunday 18:00
        d = et.date() + timedelta(days=1)
    else:  # Sunday before 18:00 or Mon-Thu daily halt -> today 18:00
        d = et.date()
    return datetime.combine(d, GLOBEX_OPEN, tzinfo=ET_TZ)


def next_globex_close(now: datetime) -> datetime:
    et = to_et(now)
    day = et.date()
    for i in range(8):
        d = day + timedelta(days=i)
        close_dt = datetime.combine(d, GLOBEX_HALT, tzinfo=ET_TZ)
        if d.weekday() <= 4 and close_dt > et:
            return close_dt
    return et


def globex_status(
    now: datetime,
    friday_cutoff: time = time(16, 50),
    whip_guard_minutes: int = 10,
) -> dict:
    et = to_et(now)
    open_now = is_globex_open(et)
    wd = et.weekday()
    whip = wd == 6 and GLOBEX_OPEN <= et.time() < (
        datetime.combine(et.date(), GLOBEX_OPEN) + timedelta(minutes=whip_guard_minutes)
    ).time()
    friday_cutoff_active = wd == 4 and friday_cutoff <= et.time() < GLOBEX_HALT
    if open_now:
        state = "OPEN"
        change_at = next_globex_close(et)
    else:
        state = "WEEKEND_CLOSED" if wd in (4, 5, 6) else "DAILY_HALT"
        change_at = next_globex_open(et)
    return {
        "is_open": open_now,
        "tradeable": open_now and not friday_cutoff_active,
        "state": state,
        "whip_guard_active": whip,
        "friday_cutoff_active": friday_cutoff_active,
        "next_change_et": change_at.isoformat(),
        "seconds_to_change": max(int((change_at - et).total_seconds()), 0),
        "now_et": et.isoformat(),
    }


def session_key(now: datetime) -> str:
    """Trading-session key rolling at 18:00 ET (Globex convention)."""
    et = to_et(now)
    return (et + timedelta(hours=6)).strftime("%Y-%m-%d")
