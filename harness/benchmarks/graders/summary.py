from copy import deepcopy

from summary import summarize

rows = [
    {"team": " Straße  ", "minutes": 7, "status": "open"},
    {"team": "STRASSE", "minutes": 4, "status": "done"},
    {"team": "  ", "minutes": 3, "status": "open"},
    {"team": None, "minutes": 8, "status": "open"},
    {"status": "done"},
    {"team": "beta", "minutes": 13, "status": "done"},
    {"team": "alpha", "status": "open"},
]
before = deepcopy(rows)
assert summarize([]) == []
assert summarize(iter(rows)) == [
    ("beta", 1, 13), ("strasse", 2, 11), ("unassigned", 3, 11), ("alpha", 1, 0)]
assert summarize(rows, statuses=[]) == []
assert summarize(rows, statuses=iter(["open", "open"])) == [
    ("unassigned", 2, 11), ("strasse", 1, 7), ("alpha", 1, 0)]
assert rows == before
