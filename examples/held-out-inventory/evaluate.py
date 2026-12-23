#!/usr/bin/env python3
"""Prepare and run the held-out inventory workflow comparison from this checkout."""

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

import meter  # noqa: E402

from harness import project, project_config, providers, runner, verifier, workflows  # noqa: E402
from harness.config import digest, pinned, read_json, require, write_json  # noqa: E402

PROFILES = ("vanilla", "guided")
SCHEDULE = ("vanilla", "guided", "guided", "vanilla")
DEFAULT = "evaluation-default"
LIVE_PROFILE = {"provider": "codex"}


def ref(path, value):
    return {"path": path, "sha256": digest(value)}


def assets():
    pins = read_json(HERE / "pins.json")
    names = {"case.json"} | {
        path.relative_to(HERE).as_posix()
        for directory in ("fixture", "graders", "answers")
        for path in (HERE / directory).glob("*.py")
    }
    require(set(pins) == names, "inventory fixture asset list differs from pins")
    return {name: pinned(HERE / name, sha) for name, sha in pins.items()}


def git(directory, *args):
    env = {
        "PATH": os.defpath,
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Inventory Evaluation Fixture",
        "GIT_COMMITTER_NAME": "Inventory Evaluation Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2025-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2025-01-01T00:00:00Z",
    }
    return subprocess.run(
        ["git", "-c", "protocol.allow=never", *args],
        cwd=directory,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout.strip()


def manifests(data, revision):
    base = json.loads(data["case.json"])
    source = sorted(name.removeprefix("fixture/") for name in data if name.startswith("fixture/"))
    base.update(
        {
            "mode": "single",
            "concurrency": 1,
            "max_attempts": 1,
            "budget": {"attempts": len(base["tasks"]), "seconds": 900},
            "source": {"revision": revision, "paths": source},
            "profiles": {DEFAULT: LIVE_PROFILE},
        }
    )
    base["integration"]["grader"] = ref("graders/integration.py", data["graders/integration.py"])
    for job in base["tasks"]:
        job["profile"] = DEFAULT
        (filename,) = job["task"]["allowed_paths"]
        for key, folder in (("grader", "graders"), ("answer", "answers")):
            name = f"{folder}/{filename}"
            job["task"][key] = ref(name, data[name])
    configurations = {}
    for label, workflow in (("vanilla", "vanilla"), ("guided", "auto")):
        spec = deepcopy(base)
        for job in spec["tasks"]:
            job["workflow"] = workflow
        configurations[label] = spec
    return configurations


def prepare(directory):
    data = assets()
    directory.mkdir(parents=True, exist_ok=True)
    require(
        not directory.is_symlink() and not any(directory.iterdir()),
        "prepare requires an empty directory",
    )
    for name, contents in data.items():
        if name == "case.json":
            continue
        path = directory / name.removeprefix("fixture/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    git(directory, "init", "--quiet", "--template=", "--object-format=sha1", "-b", "fixture")
    source = sorted(name.removeprefix("fixture/") for name in data if name.startswith("fixture/"))
    git(directory, "add", "--", *source)
    git(
        directory,
        "-c",
        "commit.gpgSign=false",
        "commit",
        "--quiet",
        "-m",
        "Pinned inventory fixture",
    )
    revision = git(directory, "rev-parse", "HEAD")
    for name, spec in manifests(data, revision).items():
        write_json(directory / (name + ".json"), spec)
    design, _ = planned_cases(directory)
    write_json(directory / "evaluation-plan.json", design)
    return design


def planned_cases(directory):
    data = assets()
    original = read_json(directory / "vanilla.json")
    revision = original["source"]["revision"]
    expected = manifests(data, revision)
    cases = {}
    for label in PROFILES:
        path = directory / (label + ".json")
        require(
            read_json(path) == expected[label], f"{label} manifest differs from the frozen case"
        )
        cases[label] = project_config.load(path)
        require(
            {f"fixture/{k}": v for k, v in cases[label].baseline.items()}
            == {k: v for k, v in data.items() if k.startswith("fixture/")},
            "starting Git tree differs from the fixture pins",
        )
    left, right = (cases[label] for label in PROFILES)
    require(left.order == right.order, "task order differs")
    order = [{"round": index // 2 + 1, "variant": label} for index, label in enumerate(SCHEDULE)]
    instructions = {}
    for label, case in cases.items():
        instructions[label] = {}
        for task_id, job in case.jobs.items():
            name, text = workflows.workflow(job["task"], job["workflow"])
            instructions[label][task_id] = {"resolved": name, "sha256": digest(text.encode())}
    return (
        {
            "case": "inventory-fulfillment",
            "source_revision": revision,
            "fixture_sha256": left.manifest["fixture_sha256"],
            "schedule": order,
            "task_order": left.order,
            "default_effort": True,
            "max_live_attempts": len(order) * len(left.order),
            "settle_seconds": 10,
            "live_requires": ["--live", "--overages-off", "ChatGPT login", "macOS sandbox"],
            "assets": {name: digest(content) for name, content in data.items()},
            "workflows": instructions,
        },
        cases,
    )


def plan(directory):
    design, cases = planned_cases(directory)
    require(
        read_json(directory / "evaluation-plan.json") == design,
        "evaluation inputs or workflow text changed after preparation",
    )
    return design, cases


def meter_summary(row):
    return {
        "source": meter.SOURCE,
        "attribution": "Account-wide meter; exclusivity is unverified.",
        "intervals": row,
    }


def summarize(rows):
    comparisons = {}
    for label in PROFILES:
        selected = [r for r in rows if r["variant"] == label]
        completed = sum(r.get("status") == "verified" for r in selected)
        entries = [r.get("resources", {}) for r in selected]
        result = {
            "started_projects": len(selected),
            "verified_projects": completed,
            "recorded_worker_attempts": sum(m.get("attempts", 0) for m in entries),
            "worker_tokens": {},
        }
        for key in ("input_tokens", "uncached_input_tokens", "output_tokens"):
            parts = [m.get("tokens", {}).get(key, {}).get("total") for m in entries]
            total = sum(parts) if parts and None not in parts else None
            result["worker_tokens"][key] = {
                "total": total,
                "per_verified_project": total / completed
                if total is not None and completed
                else None,
            }
        if selected and all(r.get("project_seconds") is not None for r in selected):
            total = sum(r["project_seconds"] for r in selected)
            result["project_seconds"] = {
                "total": total,
                "per_verified_project": total / completed if completed else None,
            }
        comparisons[label] = result
    return comparisons


def compare_allowance(rows):
    pairs = []
    for round_number in (1, 2):
        intervals = {
            row["variant"]: row.get("allowance", {}).get("intervals", {})
            for row in rows
            if row["round"] == round_number
        }
        if set(intervals) != set(PROFILES) or not all(intervals.values()):
            continue
        left, right = (intervals[variant] for variant in PROFILES)
        for key in sorted(left.get("deltas", {}).keys() | right.get("deltas", {}).keys()):
            values = [
                reading.get("deltas", {}).get(key, {}).get("account_delta_pp")
                for reading in (left, right)
            ]
            windows = [reading["before"]["windows"].get(key, {}) for reading in (left, right)]
            identifiers = {(w.get("duration_minutes"), w.get("reset_unix")) for w in windows}
            comparable = None not in values and len(identifiers) == 1
            pairs.append(
                {
                    "round": round_number,
                    "window": key,
                    "account_delta_pp": dict(zip(PROFILES, values)) if comparable else None,
                    "excluded": None if comparable else "incomplete or different reset windows",
                }
            )
    return pairs


def evaluate(directory, *, live=False, overages_off=False):
    require(live == overages_off, "live operation requires --live and --overages-off together")
    design, cases = plan(directory)
    if live:
        checks = runner.checks(LIVE_PROFILE)
        providers.authorize(LIVE_PROFILE, live, overages_off, checks)
        context = meter.open_meter(checks["codex_path"], directory)
    else:
        require(verifier.sandbox_available(), "macOS grader sandbox required for this project")
        context = contextlib.nullcontext()
    with context as observer:
        results = Path(mkdtemp(prefix="evaluation-", dir=directory))
        rows = []
        evidence = results / "report.json"

        def save(outcome):
            write_json(
                evidence,
                {
                    **design,
                    "mode": "live" if live else "offline-fake",
                    "outcome": outcome,
                    "projects": rows,
                    "comparison": summarize(rows),
                    "paired_account_movement": compare_allowance(rows),
                },
            )

        save("running")
        try:
            for slot in design["schedule"]:
                label = slot["variant"]
                row = {**slot, "status": "starting"}
                if observer:
                    before = observer.snapshot()
                    main = [v for v in before["windows"].values() if v["bucket"] == "codex"]
                    require(main, "main Codex allowance windows unavailable")
                    require(
                        all(v["used_percent"] < 100 for v in main),
                        "main Codex allowance meter reached its limit",
                    )
                    row["allowance"] = meter_summary({"before": before})
                rows.append(row)

                def announced(path):
                    row["checkpoint"] = str(path.resolve())
                    save("running")
                    print(f"Round {slot['round']} {label} · {path}", file=sys.stderr, flush=True)

                row["started"] = runner.now()
                state = project.start(
                    cases[label],
                    results,
                    live=live,
                    overages_off=overages_off,
                    mode="single",
                    announce=announced,
                )
                row.update(
                    status=state["status"],
                    reason=state["reason"],
                    ended=runner.now(),
                    jobs=state["jobs"],
                    project_seconds=state["elapsed_seconds"],
                    integration=state["integration"],
                    resources=project.usage(Path(state["checkpoint"]))["resources"],
                )
                if observer:
                    samples = row["allowance"]["intervals"]
                    save("running")
                    samples["after_immediate"] = observer.snapshot()
                    save("running")
                    time.sleep(design["settle_seconds"])
                    samples["after"] = observer.snapshot()
                    samples["deltas"] = meter.deltas(before, samples["after"])
                save("running")
                if state["status"] in ("cancelled", "paused"):
                    save("stopped")
                    return evidence
        except BaseException:
            save("stopped")
            print(f"Partial evidence · {evidence}", file=sys.stderr)
            raise
        save("complete")
        return evidence


def check_graders(directory):
    """Prove each pinned grader discriminates using trusted local fixture bytes."""
    _, cases = plan(directory)
    case = cases["vanilla"]
    require(verifier.sandbox_available(), "macOS grader sandbox required")
    correct = {
        **case.baseline,
        **{item["task"]["allowed_paths"][0]: item["answer"] for item in case.jobs.values()},
    }
    grades = [
        (key, value["task"], value["grader"], value["task"]["allowed_paths"][0])
        for key, value in case.jobs.items()
    ]
    grades.append(("integration", case.integration, case.integration_grader, "stock.py"))
    result = {}
    with TemporaryDirectory(prefix="inventory-grader-checks-") as tmp:
        for key, spec, grader, negative_file in grades:
            outcomes = []
            for candidate in (correct, {**correct, negative_file: case.baseline[negative_file]}):
                outcome = verifier.verify(
                    spec,
                    candidate,
                    grader,
                    Path(tmp),
                    external=True,
                    sandbox=True,
                )
                outcomes.append(outcome["status"])
            require(outcomes == ["verified", "verification_failed"], f"{key} did not discriminate")
            result[key] = {"reference": outcomes[0], "incorrect": outcomes[1]}
    return result


def cli(argv=None):
    root = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="action", required=True)
    for action in ("prepare", "plan", "check-graders", "run"):
        command = commands.add_parser(action, allow_abbrev=False)
        command.add_argument("directory", type=Path)
        if action == "run":
            command.add_argument("--live", action="store_true")
            command.add_argument("--overages-off", action="store_true")
    opts = root.parse_args(argv)
    try:
        if opts.action == "run":
            result = {
                "report": str(
                    evaluate(opts.directory, live=opts.live, overages_off=opts.overages_off)
                )
            }
        elif opts.action == "prepare":
            result = prepare(opts.directory)
        elif opts.action == "check-graders":
            result = check_graders(opts.directory)
        else:
            result, _ = plan(opts.directory)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, OSError, KeyError, meter.MeterError, subprocess.SubprocessError) as exc:
        root.exit(2, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(cli())
