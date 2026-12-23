def elevation_gain(readings, deadband=3):
    anchor = None
    climb = 0
    for value in readings:
        if value is None or anchor is None:
            anchor = value
        elif abs(value - anchor) >= deadband:
            climb += max(0, value - anchor)
            anchor = value
    return climb
