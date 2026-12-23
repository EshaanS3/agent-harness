from random import Random

from availability import open_starts
from desk import next_booking


class Once:
    def __init__(self, records):
        self.records = records
        self.used = False

    def __iter__(self):
        assert not self.used, "iterate the schedule only once"
        self.used = True
        yield from self.records


def eligible(busy, window, duration, step):
    return [
        candidate
        for candidate in range(window[0], window[1] - duration + 1, step)
        if all(candidate >= end or candidate + duration <= start for start, end in busy)
    ]


assert open_starts(Once([(601, 630)]), (600, 670), 25, 15) == [630, 645]
assert open_starts(Once([(0, 6), (45, 70), (8, 11), (8, 11), (10, 23)]), (5, 40), 7, 5) == [
    25, 30,
]
assert open_starts(iter([(10, 20), (30, 40)]), (5, 37), 10, 5) == [20]
assert open_starts(iter([]), (527, 550), 24, 5) == []
assert open_starts(iter([]), (527, 550), 23, 5) == [527]
assert open_starts(iter([(100, 140)]), (109, 140), 7, 15) == []
assert next_booking(
    {"A": Once([(0, 60)]), "C": Once([(30, 45)]), "B": Once([(30, 45)])}, (30, 90), 15, 15
) == (45, "B")
assert next_booking({"Y": Once([(20, 90)])}, (30, 90), 30, 10) is None

random = Random(412)
for _ in range(50):
    left = random.randrange(0, 1200)
    right = left + random.randrange(1, 121)
    size, step = random.randrange(1, 50), random.randrange(1, 30)
    agenda = []
    for _ in range(random.randrange(0, 15)):
        start = random.randrange(max(0, left - 20), right + 10)
        agenda.append((start, start + random.randrange(1, 60)))
    assert open_starts(Once(agenda), (left, right), size, step) == eligible(
        agenda, (left, right), size, step
    )
