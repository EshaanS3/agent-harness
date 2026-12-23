from datetime import datetime


def earliest(rows):
    times = {}
    winners = {}
    for row in rows:
        key = row["id"]
        instant = datetime.fromisoformat(row["at"])
        if key not in times or instant < times[key]:
            winners[key] = row.copy()
            times[key] = instant
    return list(winners.values())
