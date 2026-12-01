"""Decode the provider's 24 hourly flags into half-hour outage ranges."""

CHERNIHIV_SCHEDULE_URL = (
    "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA"
    "/main/data/Chernihivoblenergo.json"
)

OUTAGE_HALVES = {
    "yes": (False, False),
    "no": (True, True),
    "first": (True, False),
    "second": (False, True),
    "maybe": (True, True),
    "mfirst": (True, False),
    "msecond": (False, True),
}


def outage_ranges(slots):
    hours = [str(hour) for hour in range(1, 25)]
    if not isinstance(slots, dict) or slots.keys() != set(hours):
        raise ValueError("Expected a complete 24-hour schedule")
    timeline = [off for hour in hours for off in OUTAGE_HALVES[slots[hour]]]
    start = None
    for index, off in enumerate([*timeline, False]):
        if off and start is None:
            start = index
        elif not off and start is not None:
            yield start, index
            start = None
