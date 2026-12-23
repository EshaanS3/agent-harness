#!/usr/bin/env python3
"""Compare a direct Codex CLI invocation with a full harness project run."""

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "held-out-inventory"))

import meter  # noqa: E402

from harness import project, project_config, providers, report, runner, telemetry, verifier  # noqa: E402
from harness import workflows, workspace  # noqa: E402
from harness.config import digest, pinned, read_json, require, write_json  # noqa: E402
from harness.process import execute  # noqa: E402

TASK = "room-availability"
ORDER = ("standalone", "harness", "harness", "standalone")
PROFILE = {"provider": "codex"}
FAKE = {"provider": "fake", "scenario": "reference"}
OBJECTIVE = "Offer valid booking times while excluding occupied time."
SETTLE = 10


def inputs():
    hashes = read_json(HERE / "pins.json")
    require(
        set(hashes)
        == {"grader.py", "reference.py", "task.txt", "fixture/availability.py", "fixture/desk.py"},
        "unexpected fixture assets",
    )
    return {name: pinned(HERE / name, value) for name, value in hashes.items()}


def git(root, *args, author="Room Booking Fixture"):
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": author,
        "GIT_COMMITTER_NAME": author,
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2025-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2025-01-01T00:00:00Z",
    }
    return subprocess.run(
        ["git", "-c", "protocol.allow=never", *args],
        env=env,
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout.strip()


def fixture(data):
    return {
        key.removeprefix("fixture/"): value
        for key, value in data.items()
        if key.startswith("fixture/")
    }


def spec(data, revision):
    grader = {"path": "grader.py", "sha256": digest(data["grader.py"])}
    return {
        "objective": OBJECTIVE,
        "mode": "single",
        "max_attempts": 1,
        "budget": {"attempts": 1, "seconds": 360, "idle_seconds": 120},
        "source": {"revision": revision, "paths": sorted(fixture(data))},
        "profiles": {"evaluation-default": PROFILE},
        "tasks": [
            {
                "id": TASK,
                "profile": "evaluation-default",
                "workflow": "auto",
                "task": {
                    "prompt": data["task.txt"].decode().strip(),
                    "allowed_paths": ["availability.py"],
                    "category": "bug_fix",
                    "timeout": 300,
                    "grader": grader,
                    "answer": {"path": "reference.py", "sha256": digest(data["reference.py"])},
                },
            }
        ],
        "integration": {
            "criteria": "The same independent test suite also checks the desk adapter.",
            "grader": grader,
        },
    }


def plan(data, revision):
    task = spec(data, revision)["tasks"][0]["task"]
    name, guidance = workflows.workflow(task, "auto")
    return {
        "project": "room-booking",
        "source_revision": revision,
        "maximum_live_attempts": len(ORDER),
        "schedule": list(ORDER),
        "model": "CLI default",
        "effort": "CLI default",
        "harness_workflow": name,
        "workflow_sha256": digest(guidance.encode()),
        "assets": {path: digest(content) for path, content in data.items()},
        "settle_seconds": SETTLE,
    }


def prepare_source(
    directory, data, *, author="Room Booking Fixture", message="Pinned booking fixture"
):
    directory.mkdir(parents=True, exist_ok=True)
    require(
        not directory.is_symlink() and not any(directory.iterdir()),
        "prepare requires an empty directory",
    )
    source = fixture(data)
    workspace.materialize(
        directory, {**source, "grader.py": data["grader.py"], "reference.py": data["reference.py"]}
    )
    git(directory, "init", "--quiet", "--template=", "--object-format=sha1", "-b", "fixture")
    git(directory, "add", "--", *sorted(source))
    git(directory, "-c", "commit.gpgSign=false", "commit", "--quiet", "-m", message, author=author)
    return git(directory, "rev-parse", "HEAD")


def prepare(directory):
    data = inputs()
    revision = prepare_source(directory, data)
    write_json(directory / "project.json", spec(data, revision))
    design = plan(data, revision)
    write_json(directory / "plan.json", design)
    return design


def contract(directory):
    data = inputs()
    design = read_json(directory / "plan.json")
    revision = design["source_revision"]
    require(design == plan(data, revision), "the prepared evaluation plan changed")
    path = directory / "project.json"
    require(read_json(path) == spec(data, revision), "the prepared project manifest changed")
    case = project_config.load(path)
    require(case.baseline == fixture(data), "the prepared Git fixture changed")
    require(case.jobs[TASK]["grader"] == case.integration_grader, "grader mismatch")
    return design, case


def standalone(case, output, *, live, safety):
    """Invoke the official executable directly, then inspect the patch outside it."""
    output.mkdir()
    (task_id,) = case.order
    job = case.jobs[task_id]
    task = job["task"]
    command, prompt, env = providers.invocation(
        task, PROFILE if live else FAKE, job["answer"], safety.get("codex_path")
    )
    started = time.monotonic()
    row = {
        "requested": PROFILE if live else FAKE,
        "command": command,
        "input_sha256": case.manifest["fixture_sha256"],
        "grader_sha256": task["grader_sha256"],
        "started": runner.now(),
        "status": "execution_failed",
        "telemetry": None,
        "verification": {"status": "not_run"},
        "scope_violations": [],
    }
    with TemporaryDirectory(prefix="standalone-bookings-") as tmp:
        directory = Path(tmp)
        workspace.materialize(directory, case.baseline)
        events = output / "events.jsonl"
        row["process"] = execute(
            command,
            directory,
            env,
            prompt,
            task["execution_timeout_seconds"],
            events,
            output / "stderr.log",
            idle=case.settings["idle_seconds"],
        )
        trace = telemetry.parse(events, synthetic=not live)
        row["telemetry"] = trace
        try:
            result, changed, violations = workspace.inspect(
                directory,
                case.baseline,
                task["allowed_paths"],
                output / "changes.patch",
                allow_executable=False,
            )
            row.update(changed_files=changed, scope_violations=violations)
            reason = row["process"]["reason"]
            if reason in ("timeout", "idle_timeout"):
                row["status"] = "timeout"
            elif reason == "interrupted":
                row["status"] = "cancelled"
            elif reason == "exited" and trace["complete"]:
                if violations:
                    row["status"] = "scope_violation"
                else:
                    verdict = verifier.verify(
                        task,
                        result,
                        job["grader"],
                        output,
                        external=True,
                        sandbox=safety["sandbox"],
                    )
                    row.update(status=verdict["status"], verification=verdict)
        except workspace.ScopeError as exc:
            row.update(status="scope_violation", scope_violations=[str(exc)])
    row.update(ended=runner.now(), seconds=time.monotonic() - started)
    write_json(output / "run.json", row)
    return row


def harness_attempt(case, root, *, live, overages_off):
    def announced(folder):
        print(f"Harness checkpoint {folder}", file=sys.stderr, flush=True)

    state = project.start(case, root, live=live, overages_off=overages_off, announce=announced)
    folder = Path(state["checkpoint"])
    attempts = [project.attempt_row(folder, item) for item in state["attempts"]]
    require(len(attempts) <= 1, "unexpected number of harness attempts")
    return state, (attempts[0] if attempts else None)


def pair_allowance(rows):
    comparisons = []
    for index in range(0, len(rows) - 1, 2):
        a, b = rows[index : index + 2]
        first, second = a.get("meter", {}), b.get("meter", {})
        for key in sorted(first.get("deltas", {}).keys() | second.get("deltas", {}).keys()):
            values = [
                r.get("deltas", {}).get(key, {}).get("account_delta_pp") for r in (first, second)
            ]
            windows = [r["before"]["windows"].get(key, {}) for r in (first, second)]
            same = len({(w.get("duration_minutes"), w.get("reset_unix")) for w in windows}) == 1
            comparisons.append(
                {
                    "round": a["round"],
                    **({"project": a["project"]} if "project" in a else {}),
                    "window": key,
                    "account_delta_pp": (
                        dict(zip((a["variant"], b["variant"]), values))
                        if same and None not in values
                        else None
                    ),
                }
            )
    return comparisons


def compare(directory, *, live, overages_off):
    design, case = contract(directory)
    schedule = [
        ({"round": index // 2 + 1, "variant": variant}, case)
        for index, variant in enumerate(design["schedule"])
    ]
    return run_schedule(directory, design, schedule, live=live, overages_off=overages_off)


def run_schedule(directory, design, schedule, *, live, overages_off):
    require(live == overages_off, "live operation requires --live and --overages-off together")
    require(len(schedule) <= design["maximum_live_attempts"], "evaluation exceeds attempt budget")
    checks = runner.checks(PROFILE) if live else {"sandbox": verifier.sandbox_available()}
    if live:
        providers.authorize(PROFILE, live, overages_off, checks)
        context = meter.open_meter(checks["codex_path"], directory)
    else:
        require(checks["sandbox"], "macOS grader sandbox required")
        context = contextlib.nullcontext()
    with context as observer:
        result_dir = Path(mkdtemp(prefix="comparison-", dir=directory))
        rows = []
        evidence = result_dir / "report.json"

        def save(outcome):
            write_json(
                evidence,
                {
                    **design,
                    "mode": "live" if live else "offline-fake",
                    "outcome": outcome,
                    "attempts": rows,
                    "totals": {
                        variant: report.summary(
                            [
                                {
                                    "status": row["status"],
                                    "telemetry": row.get("worker", {}).get("telemetry"),
                                    "seconds": row.get("seconds"),
                                }
                                for row in rows
                                if row["variant"] == variant
                            ]
                        )
                        for variant in ("standalone", "harness")
                    },
                    "paired_account_movement": pair_allowance(rows),
                },
            )

        save("running")
        try:
            for position, (slot, case) in enumerate(schedule, start=1):
                variant = slot["variant"]
                row = {**slot, "status": "running"}
                if observer:
                    before = observer.snapshot()
                    windows = [w for w in before["windows"].values() if w["bucket"] == "codex"]
                    require(
                        windows and all(w["used_percent"] < 100 for w in windows),
                        "no usable main Codex allowance window",
                    )
                    row["meter"] = {"before": before, "exclusive": False}
                rows.append(row)
                save("running")
                label = f"{slot['project']} " if "project" in slot else ""
                print(
                    f"{label}round {row['round']} {variant} · {result_dir}",
                    file=sys.stderr,
                    flush=True,
                )
                if variant == "standalone":
                    output = result_dir / f"standalone-{position}"
                    receipt = standalone(case, output, live=live, safety=checks)
                    row.update(
                        status=receipt["status"],
                        checkpoint=str(output.resolve()),
                        seconds=receipt["seconds"],
                        worker=receipt,
                    )
                else:
                    state, receipt = harness_attempt(
                        case, result_dir, live=live, overages_off=overages_off
                    )
                    row.update(
                        status=state["status"],
                        checkpoint=state["checkpoint"],
                        seconds=state["elapsed_seconds"],
                        integration=state["integration"],
                        worker=receipt or {},
                    )
                save("running")
                if observer:
                    allowance = row["meter"]
                    allowance["after_immediate"] = observer.snapshot()
                    save("running")
                    time.sleep(design["settle_seconds"])
                    allowance["after"] = observer.snapshot()
                    allowance["deltas"] = meter.deltas(before, allowance["after"])
                save("running")
                if row["status"] in ("paused", "cancelled") or (
                    row["worker"].get("telemetry") or {}
                ).get("quota_limited"):
                    save("stopped")
                    return evidence
        except BaseException:
            save("stopped")
            print(f"Partial report · {evidence}", file=sys.stderr)
            raise
        save("complete")
        return evidence


def check(directory):
    _, case = contract(directory)
    return check_case(case)


def check_case(case):
    require(verifier.sandbox_available(), "macOS grader sandbox required")
    (task_id,) = case.order
    job = case.jobs[task_id]
    (target,) = job["task"]["allowed_paths"]
    with TemporaryDirectory(prefix="standalone-grader-check-") as tmp:
        outcomes = [
            verifier.verify(
                job["task"], submission, job["grader"], Path(tmp), external=True, sandbox=True
            )["status"]
            for submission in (case.baseline, {**case.baseline, target: job["answer"]})
        ]
    require(outcomes == ["verification_failed", "verified"], "grader did not discriminate")
    return {"incorrect": outcomes[0], "reference": outcomes[1]}


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("action", choices=["prepare", "check", "run"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--overages-off", action="store_true")
    args = parser.parse_args()
    require(args.action == "run" or not (args.live or args.overages_off), "live flags require run")
    if args.action == "prepare":
        result = prepare(args.directory)
    elif args.action == "check":
        result = check(args.directory)
    else:
        result = {
            "report": str(compare(args.directory, live=args.live, overages_off=args.overages_off))
        }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
