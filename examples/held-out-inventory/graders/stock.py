from stock import parse_stock


class Once:
    def __iter__(self):
        assert not getattr(self, "used", False), "read stock more than once"
        self.used = True
        yield from (" # inventory", "  a-1, 04 ", "", "A-1, 2", " b2,0")


assert parse_stock(Once()) == {"A-1": 6, "B2": 0}
assert parse_stock(iter(("# no rows", " "))) == {}
for bad in ("A,-3", "A,+1", "A,1.0", "A,٣", "é,5", ",0", "X,1,2", "X 1,2"):
    try:
        parse_stock(iter(("# comment", "", bad, "A,4")))
    except ValueError as exc:
        assert str(exc).startswith("line 3"), str(exc)
    else:
        raise AssertionError(f"accepted malformed record {bad!r}")
