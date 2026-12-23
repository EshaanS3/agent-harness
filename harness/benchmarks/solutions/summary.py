def summarize(rows, *, statuses=None):
    allowed = None if statuses is None else set(statuses)
    totals = {}
    for row in rows:
        if allowed is not None and row["status"] not in allowed:
            continue
        group = (row.get("team") or "").strip().casefold() or "unassigned"
        counts = totals.setdefault(group, [0, 0])
        counts[0] += 1
        counts[1] += row.get("minutes", 0)
    return sorted(((name, *counts) for name, counts in totals.items()),
                  key=lambda item: (-item[2], item[0]))
