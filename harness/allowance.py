"""Manual, single-window observations. No account access or cost conversion."""

import re
from datetime import datetime, timedelta

from .config import read_json, require, write_json

FIELDS = {"at", "used_percent", "bucket", "window", "reset_at", "exclusive", "source"}


def instant(value):
    require(isinstance(value, str), "expected timestamp")
    result = datetime.fromisoformat(value)
    require(result.tzinfo is not None, "timestamp needs UTC offset")
    return result


def validate(snapshot):
    require(isinstance(snapshot, dict) and set(snapshot) == FIELDS, "invalid snapshot fields")
    require(
        all(isinstance(snapshot[k], str) and snapshot[k].strip() for k in ("window", "bucket"))
        and snapshot["source"] == "manual",
        "manual source, window and bucket required",
    )
    value = snapshot["used_percent"]
    require(type(value) in (float, int) and 0 <= value <= 100, "invalid used_percent")
    require(type(snapshot["exclusive"]) is bool, "exclusive must be boolean")
    instant(snapshot["at"])
    instant(snapshot["reset_at"])


def records(runs):
    require(not runs.is_symlink(), "unsafe runs directory")
    for path in sorted(runs.glob("*/run.json")):
        require(not path.is_symlink() and not path.parent.is_symlink(), "unsafe record path")
        row = read_json(path)
        require(row["id"] == path.parent.name, "run ID mismatch")
        yield row


def assess(record, before, after, others=()):
    validate(before)
    validate(after)
    start, end = instant(record["started"]), instant(record["ended"])
    first, last = instant(before["at"]), instant(after["at"])
    reset = instant(before["reset_at"])
    delta = round(after["used_percent"] - before["used_percent"], 8)
    reason = None
    if record["requested"]["provider"] != "codex":
        reason = "synthetic run"
    elif not before["exclusive"] or not after["exclusive"]:
        reason = "unrelated or uncertain account activity"
    elif any(before[k] != after[k] for k in ("window", "bucket")):
        reason = "different windows or buckets"
    elif reset != instant(after["reset_at"]) or reset <= last or delta < 0:
        reason = "reset or counter reversal"
    elif not first <= start <= end <= last or max(start - first, last - end) > timedelta(minutes=5):
        reason = "ambiguous measurement interval"
    elif any(
        other["id"] != record["id"]
        and other["requested"]["provider"] == "codex"
        and first < instant(other["ended"])
        and instant(other["started"]) < last
        for other in others
    ):
        reason = "overlapping local Codex run"
    return {
        "before": before,
        "after": after,
        "confounded": reason,
        "used_percentage_points": None if reason else delta,
    }


def attach(runs, run_id, before, after):
    require(re.fullmatch("[0-9a-f]{32}", run_id), "invalid run ID")
    folder = runs / run_id
    require(not runs.is_symlink() and not folder.is_symlink(), "unsafe runs directory")
    rows = list(records(runs))
    record = next((r for r in rows if r["id"] == run_id), None)
    require(record, "run not found")
    observation = assess(record, read_json(before), read_json(after), rows)
    path = folder / "allowance.json"
    require(not path.exists() and not path.is_symlink(), "snapshot pair already recorded")
    write_json(path, observation)
    return observation
