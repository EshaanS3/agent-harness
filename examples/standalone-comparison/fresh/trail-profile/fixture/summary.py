from elevation import elevation_gain


def describe(readings, deadband=3):
    return {"climb_metres": elevation_gain(readings, deadband)}
