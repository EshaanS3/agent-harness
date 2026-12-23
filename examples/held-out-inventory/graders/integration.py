from report import build_report

assert build_report(
    iter(("# replenishment", " y , 03 ", "", "Y,2", "x,0", " z-1,4")),
    iter((("Y", 3), ("Y", 4), ("X", 1), ("Y", 2), ("Z-1", 4), ("z-1", 3))),
) == {
    "remaining": [("X", 0), ("Y", 0), ("Z-1", 0)],
    "accepted_units": 9,
    "rejected_requests": 3,
}
for lines, requests in ((["# header", "Z,?"], [("Z", 1)]), (["Z,2"], [("Z", False)])):
    try:
        build_report(iter(lines), iter(requests))
    except ValueError:
        pass
    else:
        raise AssertionError("report swallowed an upstream validation error")
