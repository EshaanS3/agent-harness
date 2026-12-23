"""Summarize the uphill elevation of a trail recording."""


def elevation_gain(readings, deadband=3):
    values = [value for value in readings if value is not None]
    return sum(max(0, current - previous) for previous, current in zip(values, values[1:]))
