from copy import deepcopy

from dedup import earliest

rows = [
    {"id": "A", "at": "2025-02-01T01:00:00Z", "label": "first"},
    {"id": "B", "at": "2025-02-01T00:10:00+01:00"},
    {"id": "A", "at": "2025-01-31T20:30:00-04:00", "label": "winner"},
    {"id": "B", "at": "2025-01-31T23:59:00Z"},
    {"id": "A", "at": "2025-02-01T00:30:00Z", "label": "tie"},
    {"id": "a", "at": "2025-02-01T00:30:00Z"},
]
original = deepcopy(rows)
assert earliest([]) == []
result = earliest(iter(rows))
assert result == [original[2], original[1], original[5]]
result[0]["label"] = "edited"
assert rows == original
assert earliest(rows[::-1]) == [original[5], original[4], original[1]]
