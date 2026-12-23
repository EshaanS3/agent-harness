"""Matched experiments and held-out evaluation of a proposed configuration."""

from collections import Counter
from uuid import uuid4

from . import providers, report, runner, workflows
from .config import (
    NAME,
    inputs,
    profile_config,
    read_json,
    require,
    task_config,
    validate_profile,
    write_json,
)


def parse_variant(argument, policies):
    label, sep, setting = argument.partition("=")
    if not sep:
        setting = label
    name, _, workflow = setting.partition(":")
    require(NAME.fullmatch(label), "invalid variant label")
    if name in policies:
        spec = policies[name]
        require(
            isinstance(spec, dict) and spec.keys() == {"profiles", "routing"},
            "policy needs profiles and routing",
        )
        levels = spec["profiles"]
        require(
            isinstance(levels, dict) and levels.keys() == set(workflows.LEVELS),
            "policy needs economy, balanced and intensive profiles",
        )
        variant = {
            "profiles": {k: validate_profile(v) for k, v in levels.items()},
            "routing": workflows.validate_routing(spec["routing"]),
        }
    else:
        variant = {"profile": profile_config(name)}
    workflows.workflow({}, workflow or "vanilla")
    return label, variant, workflow or "vanilla"


def resolve(variant, task):
    if "profile" in variant:
        return variant["profile"]
    return variant["profiles"][workflows.level(task, routing=variant["routing"])]


def bench(
    root,
    tasks,
    variants,
    repetitions,
    *,
    live=False,
    overages_off=False,
    policies=None,
    attempt_budget=12,
):
    require(len(tasks) == len(set(tasks)) and 1 <= len(tasks) <= 50, "choose distinct tasks")
    require(1 <= repetitions <= 10, "repetitions must be between 1 and 10")
    require(policies is None or isinstance(policies, dict), "policies must be a JSON object")
    configs = [parse_variant(v, policies or {}) for v in variants]
    labels = [c[0] for c in configs]
    require(len(labels) == len(set(labels)) and 2 <= len(labels) <= 8, "choose distinct variants")
    require(live == overages_off, "live operation requires --live and --overages-off together")
    require(
        not live or len(tasks) * len(variants) * repetitions <= attempt_budget,
        "experiment exceeds the live attempt budget",
    )
    contracts = [task_config(name) for name in tasks]
    safety = {}
    for _, variant, _ in configs:
        for task in contracts:
            profile = resolve(variant, task)
            require((profile["provider"] == "codex") == live, "experiment provider mismatch")
            key = tuple(sorted(profile.items()))
            if live and key not in safety:
                safety[key] = runner.checks(profile)
                providers.authorize(profile, live, overages_off, safety[key])
    prepared = [inputs(task) for task in contracts]
    require(not root.is_symlink(), "linked results directory")
    folder = root / ("benchmark-" + uuid4().hex)
    folder.mkdir(mode=0o700, parents=True)
    manifest = {
        "variants": configs,
        "tasks": contracts,
        "repetitions": repetitions,
        "live": live,
        "schedule": [],
    }
    for repeat in range(repetitions):
        for i, task in enumerate(contracts):
            shift = (repeat + i) % len(configs)
            for offset in range(len(configs)):
                manifest["schedule"].append(
                    {"task": i, "variant": (shift + offset) % len(configs), "id": uuid4().hex}
                )
    write_json(folder / "experiment.json", manifest)
    for entry in manifest["schedule"]:
        i = entry["task"]
        label, variant, workflow = configs[entry["variant"]]
        profile = resolve(variant, contracts[i])
        record = runner.attempt(
            contracts[i],
            profile,
            label,
            prepared[i],
            live=live,
            overages_off=overages_off,
            runs=folder / "workers",
            run_id=entry["id"],
            workflow=workflow,
            safety=safety.get(tuple(sorted(profile.items()))),
        )
        if (record.get("telemetry") or {}).get("quota_limited"):
            break
        if (record.get("process") or {}).get("reason") == "interrupted":
            break
    result = analyze(folder)
    write_json(folder / "report.json", result)
    return result


def manifest_rows(folder):
    manifest = read_json(folder / "experiment.json")
    names = [row[0] for row in manifest["variants"]]
    scheduled = {e["id"]: e for e in manifest["schedule"]}
    rows = report.load_records(folder / "workers", names)
    for row in rows:
        entry = scheduled.get(row["id"])
        require(entry is not None, "unexpected experiment receipt")
        label = manifest["variants"][entry["variant"]][0]
        task = manifest["tasks"][entry["task"]]
        require(
            row["profile"] == label and row["task_id"] == task["id"],
            "experiment receipt differs from schedule",
        )
    return manifest, rows, names


def analyze(folder):
    manifest, rows, names = manifest_rows(folder)
    comparison = report.compare(rows, names)
    patterns = {}
    for name in names:
        selected = [r for r in rows if r["profile"] == name]
        failures = Counter(r["status"] for r in selected if r["status"] != "verified")
        repeated = sum((r.get("telemetry") or {}).get("repeated_commands", 0) for r in selected)
        suggestions = []
        if repeated:
            suggestions.append(
                "Evaluate a workflow that reuses successful checks and changes "
                "the approach after a failed command."
            )
        if failures["verification_failed"]:
            suggestions.append("Evaluate focused regression instructions for the failing tasks.")
        if failures["timeout"]:
            suggestions.append("Review the longest retained traces and test a narrower task scope.")
        if failures["scope_violation"]:
            suggestions.append("Evaluate clearer path constraints before enabling this variant.")
        patterns[name] = {
            "repeated_commands": repeated,
            "failures": dict(failures),
            "suggestions": suggestions,
        }
    return {
        "checkpoint": str(folder.resolve()),
        "scheduled": len(manifest["schedule"]),
        "recorded": len(rows),
        "comparison": comparison,
        "patterns": patterns,
    }


def evaluate(training, heldout, baseline, candidate):
    train, first, _ = manifest_rows(training)
    test, second, names = manifest_rows(heldout)
    require(
        baseline != candidate and {baseline, candidate} <= set(names), "missing policy variants"
    )
    a = {row[0]: row[1:] for row in train["variants"]}
    b = {row[0]: row[1:] for row in test["variants"]}
    require(
        all(k in a and a[k] == b[k] for k in (baseline, candidate)), "variant definitions differ"
    )
    require(
        {t["id"] for t in train["tasks"]}.isdisjoint({t["id"] for t in test["tasks"]}),
        "training and held-out task IDs must be disjoint",
    )
    require(train["live"] == test["live"], "training and held-out evidence sources differ")
    require(
        len(first) == len(train["schedule"]) and len(second) == len(test["schedule"]),
        "both experiments must be complete",
    )
    rows = [r for r in second if r["profile"] in (baseline, candidate)]
    comparison = report.compare(rows, [baseline, candidate])
    require(
        not comparison["unequal_samples"] and comparison["matched_tasks"],
        "held-out samples must match",
    )
    by_task = {}
    for key in comparison["matched_tasks"]:
        counts = [
            sum(
                r["profile"] == name and report.task_key(r) == key and r["status"] == "verified"
                for r in rows
            )
            for name in (baseline, candidate)
        ]
        by_task[key] = {"baseline": counts[0], "candidate": counts[1]}
    summaries = [comparison["profiles"][name]["matched"] for name in (baseline, candidate)]
    totals = []
    for summary in summaries:
        metrics = summary["tokens"]
        inp = metrics["input_tokens"]["total"]
        out = metrics["output_tokens"]["total"]
        totals.append(
            (inp + out) / summary["verified"]
            if summary["verified"] and inp is not None and out is not None
            else None
        )
    comparable = None not in totals and all(
        row["baseline"] <= row["candidate"] for row in by_task.values()
    )
    return {
        "heldout_quality": by_task,
        "input_plus_output_per_verified": totals,
        "evidence": "live token proxy" if test["live"] else "synthetic",
        "eligible_for_review": bool(comparable and totals[1] < totals[0] and test["live"]),
        "comparison": comparison,
        "policy_changed": False,
    }
