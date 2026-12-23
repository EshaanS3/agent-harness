from elevation import elevation_gain
from summary import describe


class Once:
    def __init__(self, values):
        self.values = values
        self.used = False

    def __iter__(self):
        assert not self.used, "schedule was read more than once"
        self.used = True
        yield from self.values


assert elevation_gain(Once([100, 101, 102, 103, 102, 101, 100, 101, 104])) == 7
assert elevation_gain(Once([0, 2, None, 100, 103, None, -7, -3])) == 7
assert elevation_gain(Once([None, -3, -3, -4, -1, None, 50, 52]), 0) == 5
assert elevation_gain(Once([None, None, 20, None])) == 0
assert elevation_gain(Once([])) == 0
assert elevation_gain(Once([10, 13, 6, 7, 8, 9, 11, 6, 8, 9]), 3) == 9
assert elevation_gain(Once([0, 2, 4, 6]), 4) == 4
assert describe(Once([100, 102, 103, None, 900, 899, 903])) == {"climb_metres": 6}
