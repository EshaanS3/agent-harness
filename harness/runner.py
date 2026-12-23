"""One attempt, one private copy, one independent verdict."""

import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from base64 import b64encode
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, providers, telemetry, verifier, workflows, workspace
from .config import (
    Invalid,
    digest,
    fixture_digest,
    inputs,
    profile_config,
    require,
    task_config,
    write_json,
)
from .process import execute


def now():
    return datetime.now(timezone.utc).isoformat()


def checks(profile):
    return {**providers.preflight(profile), "sandbox": verifier.sandbox_available()}


def run(
    task_id,
    name="fake",
    *,
    dry_run=False,
    live=False,
    overages_off=False,
    runs=Path("runs"),
    workflow="vanilla",
):
    task = task_config(task_id)
    return attempt(
        task,
        profile_config(name),
        name,
        inputs(task),
        dry_run=dry_run,
        live=live,
        overages_off=overages_off,
        runs=runs,
        workflow=workflow,
    )


def attempt(
    task,
    profile,
    name,
    prepared,
    *,
    dry_run=False,
    live=False,
    overages_off=False,
    runs=Path("runs"),
    workflow="vanilla",
    role="",
    run_id=None,
    stop=None,
    idle=None,
    external=False,
    safety=None,
):
    require(shutil.which("git", path=os.defpath), "Git missing from system PATH")
    baseline, grader, solution = prepared
    workflow, instructions = workflows.workflow(task, workflow)
    require(profile.get("scenario") != "reference" or solution is not None, "no pinned fake answer")
    if role:
        instructions += "\n" + role
    codex = profile["provider"] == "codex"
    require(not dry_run or not (live or overages_off), "dry-run cannot authorize live use")
    if codex and not dry_run:
        require(live and overages_off, "Codex requires --live and --overages-off")
    if safety is None:
        safety = checks(profile) if codex else {"sandbox": verifier.sandbox_available()}
    command, payload, env = providers.invocation(
        task, profile, solution, safety.get("codex_path"), instructions
    )
    if dry_run:
        return {
            "status": "dry_run",
            "task": task,
            "profile": name,
            "requested": profile,
            "command": command,
            "checks": safety,
            "workflow": workflow,
            "live": False,
            "requires": ["--live", "--overages-off", "passing checks"] if codex else [],
        }
    providers.authorize(profile, live, overages_off, safety)
    require(not runs.is_symlink(), "refusing linked runs directory")
    runs.mkdir(mode=0o700, parents=True, exist_ok=True)
    retain_delta = run_id is not None
    run_id = run_id or uuid.uuid4().hex
    folder = runs / run_id
    folder.mkdir(mode=0o700)
    start = time.monotonic()
    record = {
        "id": run_id,
        "task_id": task["id"],
        "profile": name,
        "requested": profile,
        "task_sha256": digest(json.dumps(task, sort_keys=True).encode()),
        "fixture_sha256": task["fixture_sha256"],
        "input_sha256": fixture_digest(baseline),
        "workflow": workflow,
        "instructions_sha256": digest(instructions.encode()),
        "grader_sha256": task["grader_sha256"],
        "runner_version": __version__,
        "codex_version": safety.get("version"),
        "started": now(),
        "command": command,
        "safety": safety,
        "overages_off": overages_off,
        "status": "execution_failed",
        "detail": None,
        "changed_files": None,
        "scope_violations": [],
        "verification": {"status": "not_run"},
        "process": None,
        "telemetry": None,
    }
    write_json(folder / "task.json", task)
    try:
        with tempfile.TemporaryDirectory(prefix="harness-work-") as tmp:
            root = Path(tmp)
            workspace.materialize(root, baseline)
            events = folder / "events.jsonl"
            proc = execute(
                command,
                root,
                env,
                payload,
                task["execution_timeout_seconds"],
                events,
                folder / "stderr.log",
                stop=stop,
                idle=idle,
            )
            record["process"] = proc
            trace = telemetry.parse(events, synthetic=not codex)
            record["telemetry"] = trace
            files, changed, violations = workspace.inspect(
                root,
                baseline,
                task["allowed_paths"],
                folder / "changes.patch",
                allow_executable=not retain_delta,
            )
            record.update(changed_files=changed, scope_violations=violations)
        if proc["reason"] in ("timeout", "idle_timeout", "budget_timeout"):
            record.update(status="timeout", detail=proc["reason"])
        elif proc["reason"] == "cancelled":
            record.update(status="cancelled", detail="cancellation requested")
        elif proc["reason"] != "exited":
            record["detail"] = proc["reason"]
        elif not trace["complete"]:
            record["detail"] = "invalid trace or provider failure, see telemetry and events.jsonl"
        elif violations:
            record.update(status="scope_violation", detail="unsafe or out-of-scope paths")
        else:
            # Only these exact byte sets may execute if OS isolation is unavailable.
            trusted = not codex and files in (
                baseline,
                {**baseline, task["allowed_paths"][0]: solution},
            )
            result = verifier.verify(
                task,
                files,
                grader,
                folder,
                trusted_fake=trusted and not external,
                sandbox=safety["sandbox"],
                external=external,
                stop=stop,
            )
            record.update(verification=result, status=result["status"], detail=result["detail"])
            if result["status"] == "verified" and retain_delta:
                delta = {
                    path: b64encode(files[path]).decode() if path in files else None
                    for path in changed
                }
                write_json(folder / "delta.json", delta)
                record["delta_sha256"] = digest((folder / "delta.json").read_bytes())
    except workspace.ScopeError as exc:
        record.update(status="scope_violation", detail=str(exc))
    except (OSError, subprocess.SubprocessError, Invalid, KeyboardInterrupt) as exc:
        record.update(status="execution_failed", detail=f"{type(exc).__name__}: {exc}")
    finally:
        record.update(ended=now(), seconds=time.monotonic() - start)
        write_json(folder / "run.json", record)
    return record
