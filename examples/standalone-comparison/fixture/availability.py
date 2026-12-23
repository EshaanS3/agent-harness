"""Find bookable start times in a room's daily schedule."""


def open_starts(busy, window, duration, step):
    """Return available integer-minute start times on the booking grid."""
    opens, closes = window
    occupied_starts = {begin for begin, _ in busy}
    return [
        candidate
        for candidate in range(opens, closes - duration + 1, step)
        if candidate not in occupied_starts
    ]
