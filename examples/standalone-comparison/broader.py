#!/usr/bin/env python3
"""Run the frozen standalone vs harness 1.0.2 matrix on three fresh projects."""

import argparse
import json
from pathlib import Path

from compare import SETTLE, check_case, fixture, prepare_source, run_schedule, spec

from harness import __version__, project_config, workflows
from harness.config import digest, pinned, read_json, require, write_json

CASES = ("trail-profile", "recipe-scaling", "community-bulletin")
ARMS = ("standalone", "harness")
HERE = Path(__file__).resolve().parent / "fresh"


def assets(name):
    root = HERE / name
    pins = read_json(root / "pins.json")
    expected = {"case.json", "grader.py", "reference.py", "task.txt"} | {
        p.relative_to(root).as_posix() for p in (root / "fixture").glob("*.py")
    }
    require(set(pins) == expected, f"unexpected assets for {name}")
    return {key: pinned(root / key, value) for key, value in pins.items()}


def configuration(name, data, revision):
    meta = json.loads(data["case.json"])
    config = spec(data, revision)
    config["objective"] = meta["objective"]
    (task,) = config["tasks"]
    task["id"] = name
    task["task"].update(allowed_paths=[meta["target"]], category=meta["category"])
    require(meta["target"] in fixture(data), f"target missing from {name} fixture")
    config["integration"]["criteria"] = (
        "The pinned task grader also tests the unchanged public adapter."
    )
    return config


def schedule():
    slots = []
    for round_number, names in ((1, CASES), (2, CASES[::-1])):
        for name in names:
            first = (CASES.index(name) + round_number - 1) % 2
            for variant in (ARMS[first], ARMS[1 - first]):
                slots.append({"round": round_number, "project": name, "variant": variant})
    return slots


def planned_cases(directory):
    require(__version__ == "1.0.2", "this experiment requires harness 1.0.2")
    cases, descriptors = {}, {}
    for name in CASES:
        data = assets(name)
        path = directory / name / "project.json"
        stored = read_json(path)
        revision = stored["source"]["revision"]
        require(stored == configuration(name, data, revision), f"manifest changed for {name}")
        case = project_config.load(path)
        require(case.baseline == fixture(data), f"starting bytes changed for {name}")
        job = case.jobs[name]
        require(job["grader"] == case.integration_grader, f"grader mismatch for {name}")
        workflow, text = workflows.workflow(job["task"], "auto")
        descriptors[name] = {
            "source_revision": revision,
            "fixture_sha256": case.manifest["fixture_sha256"],
            "assets": {k: digest(v) for k, v in data.items()},
            "harness_workflow": workflow,
            "workflow_sha256": digest(text.encode()),
        }
        cases[name] = case
    return {
        "suite": "fresh-held-out-default-1.0.2",
        "harness_version": __version__,
        "model": "CLI default",
        "effort": "CLI default",
        "maximum_live_attempts": 12,
        "settle_seconds": SETTLE,
        "schedule": schedule(),
        "projects": descriptors,
    }, cases


def prepare(directory):
    directory.mkdir(parents=True, exist_ok=True)
    require(
        not directory.is_symlink() and not any(directory.iterdir()),
        "prepare requires an empty directory",
    )
    for name in CASES:
        data = assets(name)
        path = directory / name
        revision = prepare_source(
            path, data, author="Held-out Evaluation Fixtures", message=f"Pin {name} fixture"
        )
        write_json(path / "project.json", configuration(name, data, revision))
    design, _ = planned_cases(directory)
    write_json(directory / "plan.json", design)
    return design


def load(directory):
    design, cases = planned_cases(directory)
    require(design == read_json(directory / "plan.json"), "prepared evaluation plan changed")
    return design, cases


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
    else:
        design, cases = load(args.directory)
        if args.action == "check":
            result = {name: check_case(case) for name, case in cases.items()}
        else:
            slots = [(entry, cases[entry["project"]]) for entry in design["schedule"]]
            evidence = run_schedule(
                args.directory, design, slots, live=args.live, overages_off=args.overages_off
            )
            result = {"report": str(evidence)}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
