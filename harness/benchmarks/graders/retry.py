from retry import schedule


def plan(delays, start=2, deadline=12, cap=5):
    return schedule(delays, start=start, deadline=deadline, cap=cap)


def bounded():
    yield from (0, 12, 6, 0, 1)
    raise AssertionError("read past deadline")


def expect_value_error(action):
    try:
        action()
    except ValueError:
        return
    raise AssertionError("missing ValueError")


assert list(plan(bounded())) == [2, 7, 12, 12]
assert list(plan([2, 4], cap=0)) == [2, 2]
assert list(plan([])) == list(plan([1], deadline=1)) == []
steps = plan(iter([1, 2, -1]))
assert iter(steps) is steps and next(steps) == 3 and next(steps) == 5
expect_value_error(lambda: next(steps))
for invalid_delay in (True, 1.2, "1"):
    steps = plan([invalid_delay])
    expect_value_error(lambda: next(steps))

# Check the call and first advance together. An invalid option must raise
# before any result, including when the delay stream is empty.
for invalid_options in ({"start": False}, {"deadline": -1}, {"cap": 1.5}):
    expect_value_error(lambda: next(plan([], **invalid_options)))
