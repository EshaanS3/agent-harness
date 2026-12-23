from report import build_report

assert build_report(iter(("z,3", "A,1")), iter((("Z", 2), ("MISSING", 4), ("Z", 1)))) == {
    "remaining": [("A", 1), ("Z", 0)],
    "accepted_units": 3,
    "rejected_requests": 1,
}
assert build_report(iter(()), iter(())) == {
    "remaining": [],
    "accepted_units": 0,
    "rejected_requests": 0,
}
