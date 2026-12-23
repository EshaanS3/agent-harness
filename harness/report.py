"""Descriptive comparisons on the intersection of identical task specifications."""

import json
from collections import Counter

from .allowance import assess, records
from .config import read_json, require
from .telemetry import COUNTERS


def load_records(runs, names=None):
    selected = []
    rows = list(records(runs))
    for row in rows:
        if names is None or row["profile"] in names:
            snap = runs / row["id"] / "allowance.json"
            require(not snap.is_symlink(), "unsafe snapshot path")
            if snap.is_file():
                data = read_json(snap)
                row["allowance"] = assess(row, data["before"], data["after"], rows)
            selected.append(row)
    return selected


def task_key(row):
    return row["task_id"] + "@" + row["task_sha256"]


def summary(rows):
    count = len(rows)
    failures = Counter(r["status"] for r in rows if r["status"] != "verified")
    wins = count - sum(failures.values())

    def resource(values):
        known = [v for v in values if v is not None]
        total = sum(known) if known and len(known) == count else None
        return {
            "covered_attempts": len(known),
            "total": total,
            "per_success": total / wins if wins and total is not None else None,
        }

    tokens = {}
    for key in (*COUNTERS, "uncached_input_tokens"):
        values = []
        for row in rows:
            trace = row["telemetry"]
            values.append(trace["tokens"][key] if trace and trace["complete"] else None)
        tokens[key] = resource(values)
    quota = [r.get("allowance", {}) for r in rows]
    windows = {
        (q["before"]["bucket"], q["before"]["window"], q["before"]["reset_at"])
        for q in quota
        if q.get("used_percentage_points") is not None
    }
    allowance = resource(q.get("used_percentage_points") for q in quota)
    if len(windows) > 1:
        allowance.update(total=None, per_success=None)
    allowance["windows"] = sorted(windows)
    allowance["confounded"] = dict(Counter(q["confounded"] for q in quota if q.get("confounded")))
    return {
        "attempts": count,
        "verified": wins,
        "success_rate": wins / count if count else None,
        "failures": dict(failures),
        "elapsed_seconds": resource(r["seconds"] for r in rows),
        "tokens": tokens,
        "allowance_percentage_points": allowance,
    }


def compare(rows, names):
    require(len(names) >= 2 and len(set(names)) == len(names), "choose distinct profiles")
    groups = {n: [r for r in rows if r["profile"] == n] for n in names}
    counts = {n: Counter(map(task_key, group)) for n, group in groups.items()}
    shared = set.intersection(*(set(c) for c in counts.values()))
    unequal = any(c != counts[names[0]] for c in counts.values())
    notes = [
        "Descriptive only. Small samples do not establish savings.",
        "Null totals indicate absent or partial coverage. Token counts are not quota.",
    ]
    if not shared:
        notes.append("No matching task revisions.")
    if unequal:
        notes.append("Unequal samples. Matched figures retain all attempts on shared tasks.")
    if any(r["requested"]["provider"] == "fake" for r in rows):
        notes.append("Fake counts are synthetic.")
    if any(
        len({json.dumps(r["requested"], sort_keys=True) for r in group}) > 1
        for group in groups.values()
    ):
        notes.append("A profile's requested settings changed between runs.")
    if len({(r["runner_version"], r["codex_version"]) for r in rows}) > 1:
        notes.append("Runner or Codex versions differ.")
    profiles = {}
    for name, group in groups.items():
        matched = [r for r in group if task_key(r) in shared]
        profiles[name] = {
            "tasks": dict(counts[name]),
            "all": summary(group),
            "matched": summary(matched),
        }
    windows = [p["matched"]["allowance_percentage_points"] for p in profiles.values()]
    if any(w["total"] is None for w in windows) or any(
        w["windows"] != windows[0]["windows"] for w in windows
    ):
        notes.append("Matched allowance measurements unavailable, incomplete or incomparable.")
    return {
        "matched_tasks": sorted(shared),
        "unequal_samples": unequal,
        "profiles": profiles,
        "notes": notes,
    }


def history(runs):
    """Pool evidence by requested configuration and retain measurement coverage."""
    roots = [runs]
    for pattern in ("project-*", "benchmark-*"):
        roots.extend(
            path / "workers" for path in sorted(runs.glob(pattern)) if not path.is_symlink()
        )
    groups = {}
    for root in roots:
        for row in load_records(root):
            config = row["requested"]
            workflow = row.get("workflow", "vanilla")
            key = json.dumps([config, workflow, row.get("instructions_sha256")], sort_keys=True)
            groups.setdefault(key, []).append(row)
    result = []
    for key, rows in sorted(groups.items()):
        requested, workflow, instructions = json.loads(key)
        observed = Counter(
            (r["telemetry"].get("observed") or {}).get("model") for r in rows if r.get("telemetry")
        )
        result.append(
            {
                "requested": requested,
                "workflow": workflow,
                "instructions_sha256": instructions,
                "observed_models": [
                    {"model": model, "attempts": count} for model, count in observed.items()
                ],
                "task_revisions": len({task_key(r) for r in rows}),
                "resources": summary(rows),
            }
        )
    return {
        "configurations": result,
        "note": "Descriptive across retained receipts. Tasks and versions may differ.",
    }
