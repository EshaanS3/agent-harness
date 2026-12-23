def schedule(delays, *, start, deadline, cap):
    if any(type(n) is not int or n < 0 for n in (start, deadline, cap)):
        raise ValueError("invalid window")
    when = start
    for delay in delays:
        if type(delay) is not int or delay < 0:
            raise ValueError("invalid delay")
        when += min(delay, cap)
        if when > deadline:
            break
        yield when
