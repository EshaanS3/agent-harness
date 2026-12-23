from recipe import scale
from shopping import shopping_list


class Once:
    def __init__(self, values):
        self.values = values
        self.used = False

    def __iter__(self):
        assert not self.used, "read the ingredient stream more than once"
        self.used = True
        yield from self.values


assert scale(Once([]), 3, 5) == []
assert scale(Once([("rice", "2/4"), ("Salt", "7/8"), ("rice", "3/2"), ("salt", "2")]), 4, 3) == [
    ("rice", "3/2"), ("Salt", "21/32"), ("salt", "3/2"),
]
assert scale(Once([("water", "2/3"), ("water", "1/3"), ("herbs", "1")]), 1, 6) == [
    ("water", "6"), ("herbs", "6"),
]
assert scale(Once([("pinch", "1/999983")]), 19, 7) == [("pinch", "7/18999677")]
assert shopping_list(Once([("chive", "1/12"), ("corn", "2"), ("chive", "1/4")]), 2, 3) == [
    "1/2 chive", "3 corn",
]
