def ordered(rows):
    return sorted(rows, key=lambda row: (
        not row.get("urgent", False), row.get("due") is None,
        row.get("due") or "", row["id"]))


def next_job(rows):
    return min(rows, default=None, key=lambda row: (
        not row.get("urgent", False), row.get("due") is None,
        row.get("due") or "", row["id"]))
