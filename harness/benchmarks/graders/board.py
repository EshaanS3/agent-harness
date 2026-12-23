import board
import storage

opened = {"status": "open"}
closed = {"status": "done"}
log = [
    ("z", 0, opened), ("b", 4, None), ("b", 2, opened), ("c", 9, closed),
    ("a", 3, closed), ("c", 1, opened), ("a", 3, opened), ("z", 0, opened),
    ("x", 0, None), ("x", 1, opened), ("e", 2, opened), ("e", 2, None),
]
assert board.open_jobs([]) == []
assert board.open_jobs(iter(log)) == ["a", "x", "z"]
assert board.open_jobs([("r", 0, opened), ("r", 1, closed)]) == []
calls = []


def adapter(events):
    calls.append(events)
    return iter([{"key": "adapter", "rev": 7, "data": opened}])


storage.read_log = board.read_log = adapter
assert board.open_jobs([]) == ["adapter"] and calls == [[]]
