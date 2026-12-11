"""Fetch the Pi Zero schedule source from the Home Assistant container."""
import json
import sys
from datetime import datetime, timedelta
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from outage_slots import CHERNIHIV_SCHEDULE_URL, outage_ranges


def summarize(days, group, now):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def ranges(day):
        return outage_ranges(days[str(int(day.timestamp()))][f"GPV{group}"])

    periods = [(midnight + timedelta(minutes=start * 30),
                midnight + timedelta(minutes=end * 30)) for start, end in ranges(midnight)]
    tomorrow = midnight + timedelta(days=1)
    try:
        tomorrow_ranges = list(ranges(tomorrow))
    except (KeyError, ValueError, TypeError):
        tomorrow_ranges = []
    midnight_period = next((end for start, end in tomorrow_ranges if start == 0), None)
    if midnight_period is not None:
        end = tomorrow + timedelta(minutes=midnight_period * 30)
        if periods and periods[-1][1] == tomorrow:
            periods[-1] = periods[-1][0], end
        else:
            periods.append((tomorrow, end))

    active = any(start <= now < end for start, end in periods)
    upcoming = next(((start, end) for start, end in periods if start > now), None)
    # The display can look past a running outage and beyond midnight without
    # changing the reminder or shutdown window.
    oled_start = upcoming[0] if upcoming else next(
        (tomorrow + timedelta(minutes=start * 30) for start, _ in tomorrow_ranges if start > 0),
        None,
    )
    next_slot = None
    next_start = None
    if upcoming:
        start, end = upcoming
        next_slot = {
            "start_time": start.strftime("%H:%M"),
            "end_time": end.strftime("%H:%M"),
            "delta_min": round((start - now).total_seconds() / 60),
        }
        if not active:
            next_start = start.isoformat()
    return {
        "ok": True,
        "is_outage_now": active,
        "next_outage": next_slot,
        "next_shutdown_at": next_start,
        "next_oled_outage_at": oled_start.isoformat() if oled_start else None,
        "status": ("Scheduled outage active" if active else
                   "Schedule available" if upcoming else "No more outages scheduled today"),
    }


def main(group):
    try:
        with urlopen(CHERNIHIV_SCHEDULE_URL, timeout=15) as response:
            days = json.load(response)["fact"]["data"]
        return summarize(days, group, datetime.now(ZoneInfo("Europe/Kyiv")))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Schedule refresh failed: {type(error).__name__}", file=sys.stderr)
        return {"ok": False, "status": "Schedule stale or unavailable",
                "next_outage": None, "next_shutdown_at": None, "next_oled_outage_at": None}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1])))
