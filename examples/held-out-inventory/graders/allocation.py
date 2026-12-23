from allocation import allocate

stock = {"AB": 5, "EMPTY": 0}
assert allocate(stock, iter(())) == (stock, [])
remaining, decisions = allocate(
    stock, iter((("AB", 4), ("AB", 2), ("AB", 1), ("AB", 1), ("ab", 1), ("EMPTY", 1)))
)
assert remaining == {"AB": 0, "EMPTY": 0}
assert decisions == [True, False, True, False, False, False]
assert all(type(result) is bool for result in decisions)
assert stock == {"AB": 5, "EMPTY": 0}
assert remaining is not stock
assert allocate({}, iter((("MISSING", 1),))) == ({}, [False])
for units in (True, 0, -1, 1.5, "1"):
    try:
        allocate(stock, iter((("AB", 1), ("MISSING", units))))
    except ValueError:
        pass
    else:
        raise AssertionError(f"accepted invalid quantity {units!r}")
    assert stock == {"AB": 5, "EMPTY": 0}
