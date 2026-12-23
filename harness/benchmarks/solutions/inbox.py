import json


def decode(lines):
    accepted, rejected = [], []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            rejected.append(number)
            continue
        if (isinstance(row, dict) and isinstance(row.get("id"), str)
                and row["id"].strip() and type(row.get("minutes")) is int
                and row["minutes"] >= 0):
            accepted.append({"id": row["id"].strip(), "minutes": row["minutes"]})
        else:
            rejected.append(number)
    return accepted, rejected
