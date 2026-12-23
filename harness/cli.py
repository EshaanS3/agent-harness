"""Command-line entry point."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import (
    __version__,
    allowance,
    experiments,
    project,
    project_config,
    report,
    runner,
    workflows,
)
from .config import DATA, inputs, profile_config, read_json, task_config, task_ids


def parser():
    root = argparse.ArgumentParser(prog="harness")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="check local prerequisites without inference")
    commands.add_parser("list", help="list pinned tasks and profiles")
    commands.add_parser("history", help="summarize retained model and workflow evidence")
    run = commands.add_parser(
        "run", allow_abbrev=False, help="make a single attempt in a fresh copy"
    )
    run.add_argument("task")
    run.add_argument("--profile", default="fake")
    run.add_argument("--workflow", choices=[*workflows.WORKFLOWS, "auto"], default="vanilla")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--live", action="store_true", help="authorize a subscription run")
    run.add_argument(
        "--overages-off", action="store_true", help="attest that paid overages are disabled"
    )
    compare = commands.add_parser("compare", help="compare local records")
    compare.add_argument("profiles", nargs="+")
    compare.add_argument("--json", action="store_true")
    snap = commands.add_parser("snapshot", help="attach one pair of manual observations")
    snap.add_argument("run_id")
    snap.add_argument("before", type=Path)
    snap.add_argument("after", type=Path)
    init = commands.add_parser("init", help="write a working example project")
    init.add_argument("directory", type=Path)
    launch = commands.add_parser("project", allow_abbrev=False, help="run a dependency graph")
    launch.add_argument("manifest", type=Path)
    launch.add_argument("--mode", choices=["single", "parallel"])
    resume = commands.add_parser("resume", allow_abbrev=False, help="continue a project checkpoint")
    resume.add_argument("manifest", type=Path)
    resume.add_argument("checkpoint", type=Path)
    resume.add_argument("--recover", action="store_true", help="acknowledge interrupted work")
    for cmd in (launch, resume):
        cmd.add_argument("--live", action="store_true")
        cmd.add_argument("--overages-off", action="store_true")
        cmd.add_argument("--quota", type=Path, help="fresh manual usage observation")
    for name in ("checkpoint", "cancel", "usage", "analyze"):
        cmd = commands.add_parser(name)
        cmd.add_argument("checkpoint", type=Path)
    bench = commands.add_parser(
        "benchmark", allow_abbrev=False, help="run a matched experiment (offline by default)"
    )
    bench.add_argument("--task", action="append", required=True)
    bench.add_argument("--variant", action="append", required=True)
    bench.add_argument("--repetitions", type=int, default=1)
    bench.add_argument("--policies", type=Path)
    bench.add_argument("--live", action="store_true")
    bench.add_argument("--overages-off", action="store_true")
    bench.add_argument("--attempt-budget", type=int, default=12)
    evaluate = commands.add_parser("evaluate", help="evaluate a proposal on held-out tasks")
    evaluate.add_argument("training", type=Path)
    evaluate.add_argument("heldout", type=Path)
    evaluate.add_argument("baseline")
    evaluate.add_argument("candidate")
    return root


def show_report(data):
    for kind in ("all", "matched"):
        if kind == "matched" and not data["unequal_samples"]:
            continue
        print(f"\n{kind.title()} attempts")
        for name, profile in data["profiles"].items():
            row = profile[kind]
            rate = row["success_rate"]
            pct = f"{rate:.1%}" if rate is not None else "n/a"
            print(
                f"{name}  {row['verified']}/{row['attempts']} verified ({pct})  "
                f"failures {row['failures']}"
            )
            print(f"  {'measure':26} {'total':>12} {'per success':>12} {'coverage':>10}")
            metrics = {
                "elapsed_seconds": row["elapsed_seconds"],
                **row["tokens"],
                "allowance (pp)": row["allowance_percentage_points"],
            }
            for key, metric in metrics.items():
                values = [
                    "n/a" if v is None else f"{v:.6g}"
                    for v in (metric["total"], metric["per_success"])
                ]
                print(
                    f"  {key:26} {values[0]:>12} {values[1]:>12} "
                    f"{metric['covered_attempts']:>7}/{row['attempts']}"
                )
            if metrics["allowance (pp)"]["confounded"]:
                print("  Confounded observations", metrics["allowance (pp)"]["confounded"])
    print("\nMatched tasks", ", ".join(t.split("@")[0] for t in data["matched_tasks"]) or "none")
    for note in data["notes"]:
        print("-", note)


def main(argv=None):
    args = parser().parse_args(argv)
    runs = Path("runs")
    try:
        if args.command == "init":
            result = {"manifest": str(project.demo(args.directory))}
        elif args.command in ("project", "resume"):
            settings = project_config.load(args.manifest)
            opts = {
                "live": args.live,
                "overages_off": args.overages_off,
                "quota": read_json(args.quota) if args.quota else None,
            }
            if args.command == "project":
                result = project.start(
                    settings,
                    runs,
                    mode=args.mode,
                    **opts,
                    announce=lambda folder: print(f"Checkpoint {folder}", file=sys.stderr),
                )
            else:
                result = project.run(settings, args.checkpoint, recover=args.recover, **opts)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["status"] == "verified" else 1
        elif args.command == "checkpoint":
            result = project.inspect(args.checkpoint)
        elif args.command == "cancel":
            result = project.cancel(args.checkpoint)
        elif args.command == "usage":
            result = project.usage(args.checkpoint)
        elif args.command == "history":
            result = report.history(runs)
        elif args.command == "benchmark":
            result = experiments.bench(
                runs,
                args.task,
                args.variant,
                args.repetitions,
                live=args.live,
                overages_off=args.overages_off,
                attempt_budget=args.attempt_budget,
                policies=read_json(args.policies) if args.policies else None,
            )
        elif args.command == "analyze":
            result = experiments.analyze(args.checkpoint)
        elif args.command == "evaluate":
            result = experiments.evaluate(
                args.training, args.heldout, args.baseline, args.candidate
            )
        elif args.command == "doctor":
            for name in task_ids():
                inputs(task_config(name))
            result = {
                "python": sys.version.split()[0],
                "runner": __version__,
                "git": shutil.which("git", path=os.defpath),
                "pinned_tasks": len(task_ids()),
                **runner.checks(profile_config("baseline")),
                "overages_disabled": None,
            }
        elif args.command == "list":
            result = {
                "tasks": {k: task_config(k).get("category") for k in task_ids()},
                "profiles": {k: profile_config(k) for k in read_json(DATA / "profiles.json")},
            }
        elif args.command == "snapshot":
            result = allowance.attach(runs, args.run_id, args.before, args.after)
        elif args.command == "compare":
            data = report.compare(report.load_records(runs, args.profiles), args.profiles)
            if not args.json:
                show_report(data)
                return 0
            result = data
        else:
            result = runner.run(
                args.task,
                args.profile,
                dry_run=args.dry_run,
                live=args.live,
                overages_off=args.overages_off,
                runs=runs,
                workflow=args.workflow,
            )
            if not args.dry_run:
                print(result["status"], runs / result["id"] / "run.json", result["detail"] or "")
                return 0 if result["status"] == "verified" else 1
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            json.dumps(
                {"status": getattr(exc, "status", "invalid_configuration"), "detail": str(exc)}
            ),
            file=sys.stderr,
        )
        return 2
