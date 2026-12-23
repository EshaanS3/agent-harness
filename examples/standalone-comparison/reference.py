def open_starts(busy, window, duration, step):
    opens, closes = window
    appointments = sorted(busy)
    starts = []
    index = 0
    for candidate in range(opens, closes - duration + 1, step):
        while index < len(appointments) and appointments[index][1] <= candidate:
            index += 1
        if index == len(appointments) or appointments[index][0] >= candidate + duration:
            starts.append(candidate)
    return starts
