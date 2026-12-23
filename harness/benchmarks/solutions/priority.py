def priority_key(row):
    due = row.get("due")
    return (not row.get("urgent", False), due is None, due or "", row["id"])


def ordered(rows):
    return sorted(rows, key=priority_key)


def next_job(rows):
    return min(rows, default=None, key=priority_key)
