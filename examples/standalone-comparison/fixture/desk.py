"""Offer the earliest slot across rooms."""

from availability import open_starts


def next_booking(rooms, window, duration, step):
    offers = []
    for room, busy in rooms.items():
        starts = open_starts(busy, window, duration, step)
        if starts:
            offers.append((starts[0], room))
    return min(offers, default=None)
