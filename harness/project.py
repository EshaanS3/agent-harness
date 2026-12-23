"""Durable DAG execution. The scheduler alone updates the journal."""

import signal
import time
from base64 import b64decode
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from uuid import uuid4

from . import providers, report, runner, verifier, workflows, workspace
from .allowance import instant, validate
from .config import Invalid, digest, read_json, require, write_json


class Conflict(Invalid):
    status = "conflict"


def demo(directory):
    directory.mkdir(parents=True, exist_ok=True)
    require(not any(directory.iterdir()), "project init needs an empty directory")
    source = b"""from dedup import earliest
from summary import summarize

rows = [
    {"id": "a", "at": "2026-01-01T02:00:00Z", "team": " Ops ", "status": "open", "minutes": 25},
    {"id": "a", "at": "2026-01-01T01:00:00Z", "team": "OPS", "status": "open", "minutes": 3},
    {"id": "b", "at": "2026-01-01T01:00:00Z", "team": "ops", "status": "open", "minutes": 1},
]
assert summarize(earliest(rows)) == [("ops", 2, 4)]
"""
    (directory / "integration.py").write_bytes(source)
    spec = {
        "objective": "Keep the earliest job observations and summarize their team workload.",
        "mode": "single",
        "concurrency": 2,
        "budget": {"attempts": 6, "seconds": 120},
        "roles": {"data-checks": "Pay particular attention to one-pass inputs and stable order."},
        "tasks": [
            {"id": "dedup", "benchmark": "python-dedup-001", "role": "data-checks"},
            {"id": "summary", "benchmark": "python-summary-001"},
            {"id": "board", "benchmark": "python-board-001", "depends_on": ["dedup", "summary"]},
        ],
        "integration": {
            "criteria": "Deduplication and team summarization compose correctly.",
            "grader": {"path": "integration.py", "sha256": digest(source)},
        },
    }
    write_json(directory / "project.json", spec)
    return directory / "project.json"


def state_path(folder):
    require(folder.is_dir() and not folder.is_symlink(), "invalid checkpoint directory")
    return folder / "checkpoint.json"


def inspect(folder):
    path = state_path(folder)
    require(not path.is_symlink(), "linked checkpoint")
    return read_json(path)


def cancel(folder):
    state = inspect(folder)
    if state["status"] not in ("ready", "running"):
        return {"status": state["status"], "checkpoint": str(folder)}
    (folder / "cancel").touch(exist_ok=True)
    return {"status": "cancellation_requested", "checkpoint": str(folder)}


def start(project, root, *, live=False, overages_off=False, mode=None, quota=None, announce=None):
    require(live == overages_off, "live operation requires --live and --overages-off together")
    require(mode in (None, "single", "parallel"), "invalid execution mode")
    folder = root / ("project-" + uuid4().hex)
    require(not root.is_symlink(), "linked results directory")
    folder.mkdir(parents=True, mode=0o700)
    state = {
        "schema": 1,
        "status": "ready",
        "live": live,
        "mode": mode or project.manifest["config"].get("mode", "single"),
        "manifest": project.manifest,
        "attempts": [],
        "jobs": {name: "pending" for name in project.order},
        "worker_runs": {},
        "elapsed_seconds": 0.0,
        "last_quota_at": None,
        "integration": None,
        "reason": None,
        "checkpoint": str(folder.resolve()),
    }
    write_json(folder / "checkpoint.json", state)
    if announce:
        announce(folder)
    return run(project, folder, live=live, overages_off=overages_off, quota=quota)


def preflight(project, live, overages_off):
    if not live:
        return {"fake": {"sandbox": verifier.sandbox_available()}}
    require(overages_off, "live operation requires --overages-off")
    profiles = project.profiles
    config = project.manifest["config"]
    selected = {
        job.get(
            "profile", workflows.level(job["task"], job.get("risk", "auto"), config.get("routing"))
        )
        for job in project.jobs.values()
    }
    if config.get("max_attempts", 1) == 2:
        selected.update(("balanced", "intensive"))
    safety = {}
    for name in sorted(selected):
        safety[name] = runner.checks(profiles[name])
        providers.authorize(profiles[name], live, overages_off, safety[name])
    return safety


def attempt_row(folder, entry):
    receipt = folder / "workers" / entry["id"] / "run.json"
    return read_json(receipt) if receipt.is_file() else None


def close_attempt(folder, state, entry, error=None):
    row = attempt_row(folder, entry)
    entry["status"] = row["status"] if row else "lost"
    entry["detail"] = row.get("detail") if row else error or "no completed worker receipt"
    if row and row["telemetry"] and row["telemetry"]["complete"]:
        usage = row["telemetry"]["tokens"]
        if usage["input_tokens"] is not None and usage["output_tokens"] is not None:
            entry["tokens"] = usage["input_tokens"] + usage["output_tokens"]
    name = entry["task"]
    state["jobs"][name] = entry["status"]
    if entry["status"] == "verified":
        state["worker_runs"][name] = entry["id"]
    return bool(row and (row["telemetry"] or {}).get("quota_limited"))


def ancestors(project, name):
    needed, pending = set(), list(project.jobs[name]["depends_on"])
    while pending:
        parent = pending.pop()
        if parent not in needed:
            needed.add(parent)
            pending.extend(project.jobs[parent]["depends_on"])
    return needed


def merge(project, folder, state, selected):
    files = dict(project.baseline)
    last_writer = {}
    for name in project.order:
        if name not in selected:
            continue
        worker = folder / "workers" / state["worker_runs"][name]
        row = read_json(worker / "run.json")
        path = worker / "delta.json"
        require(digest(path.read_bytes()) == row.get("delta_sha256"), "verified delta damaged")
        delta = read_json(path)
        require(
            set(delta) <= set(project.jobs[name]["task"]["allowed_paths"]),
            "verified delta outside scope",
        )
        parents = ancestors(project, name)
        for filename, content in delta.items():
            after = b64decode(content, validate=True) if content is not None else None
            previous = last_writer.get(filename)
            if previous and previous not in parents:
                raise Conflict(f"{previous} and {name} both changed {filename}")
            if after is None:
                files.pop(filename, None)
            else:
                files[filename] = after
            last_writer[filename] = name
    paths = sorted(files)
    for name in paths:
        if any(str(parent) in files for parent in Path(name).parents):
            raise Conflict(f"file and directory overlap at {name}")
    return files


def route(project, state, name):
    job = project.jobs[name]
    prior = [a for a in state["attempts"] if a["task"] == name]
    tier = workflows.level(
        job["task"], job.get("risk", "auto"), project.manifest["config"].get("routing")
    )
    profile = job.get("profile", tier)
    if (
        prior
        and prior[-1]["status"] == "verification_failed"
        and profile in ("economy", "balanced")
    ):
        tier = workflows.LEVELS[workflows.LEVELS.index(profile) + 1]
        profile = tier
    if not state["live"]:
        profile = job.get("fake_profile", "fake" if job["answer"] is not None else "fake-broken")
    return tier, profile


def may_retry(project, state, entry):
    job = project.jobs[entry["task"]]
    limit = project.manifest["config"].get("max_attempts", 1)
    count = sum(a["task"] == entry["task"] for a in state["attempts"])
    previous = entry["profile"]
    return (
        count < limit
        and state["live"]
        and entry["status"] == "verification_failed"
        and previous in ("economy", "balanced")
        and (job.get("profile") is None or job["profile"] == previous)
    )


def admission(project, state, deadline, quota):
    limits = project.settings
    if len(state["attempts"]) >= limits["attempts"]:
        return "attempt budget reached"
    if time.monotonic() >= deadline:
        return "time budget reached"
    attempts = state["attempts"]
    if limits["tokens"] is not None:
        counts = [a.get("tokens") for a in attempts]
        if None in counts:
            return "usage coverage missing"
        if sum(counts) >= limits["tokens"]:
            return "observed token budget reached"
    policy = limits["quota"]
    if state["live"] and policy is not None:
        if not quota:
            return "fresh subscription observation required"
        current = datetime.now(timezone.utc)
        at = instant(quota["at"])
        if (
            not quota["exclusive"]
            or quota["bucket"] != policy["bucket"]
            or quota["window"] != policy["window"]
            or not 0 <= (current - at).total_seconds() <= policy["max_age_seconds"]
            or current >= instant(quota["reset_at"])
            or state["last_quota_at"]
            and at <= instant(state["last_quota_at"])
        ):
            return "quota observation stale, reused or incompatible"
        if quota["used_percent"] >= policy["max_used_percent"]:
            return "observed subscription threshold reached"
    return None


def integrate(project, folder, state, stop, fresh_verdicts=()):
    try:
        result = merge(project, folder, state, set(project.jobs))
    except Conflict as exc:
        return {"status": "conflict", "detail": str(exc)}
    status = stop()
    if status:
        return {"status": status, "detail": "stopped before integration grading"}
    trusted_fake = not (state["live"] or project.external)
    sandbox = verifier.sandbox_available()
    key = verifier.verification_key(
        project.integration,
        result,
        project.integration_grader,
        trusted_fake=trusted_fake,
        sandbox=sandbox,
        supervised=True,
    )
    verified = next(
        (
            {
                "status": "verified",
                "detail": None,
                "isolation": verdict["isolation"],
                "key": key,
                "reused_from": run_id,
            }
            for run_id, verdict in fresh_verdicts
            if key is not None and verdict.get("key") == key
        ),
        None,
    )
    if verified is None:
        verified = verifier.verify(
            project.integration,
            result,
            project.integration_grader,
            folder,
            external=True,
            trusted_fake=trusted_fake,
            sandbox=sandbox,
            stop=stop,
        )
    if verified["status"] == "verified":
        status = stop()
        if status:
            return {"status": status, "detail": "stopped before integration export"}
        (folder / "integration.patch").write_bytes(workspace.diff(project.baseline, result, set()))
    return verified


def run(project, folder, *, live=False, overages_off=False, recover=False, quota=None):
    try:
        import fcntl
    except ImportError as exc:
        raise Invalid("project execution requires POSIX filesystem locking") from exc
    path = state_path(folder)
    with (folder / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Invalid("checkpoint already has an active scheduler") from exc
        state = inspect(folder)
        require(
            state["schema"] == 1 and state["manifest"] == project.manifest,
            "project differs from checkpoint",
        )
        require(state["live"] == live and live == overages_off, "execution mode/consent mismatch")
        if state["status"] == "verified":
            return state
        safety = preflight(project, live, overages_off)
        if quota is not None:
            validate(quota)
        if state["status"] == "running":
            # A killed scheduler may leave processes alive or consume unobserved usage.
            require(recover, "unclean shutdown: check for surviving workers, then resume --recover")
            state["elapsed_seconds"] += state.get("segment_elapsed_seconds", 0.0) + 1.0
        for entry in state["attempts"]:
            if entry["status"] == "running":
                if close_attempt(folder, state, entry):
                    state["jobs"][entry["task"]] = "quota_limited"
                    state.update(
                        reason="provider reported quota exhaustion", paused_at=runner.now()
                    )
                elif may_retry(project, state, entry):
                    state["jobs"][entry["task"]] = "pending"
        for name, status in state["jobs"].items():
            if status in {"lost", "cancelled"}:
                require(recover, "resume --recover to retry interrupted work")
                used_recovery = any(
                    a["task"] == name and a.get("recovery") for a in state["attempts"]
                )
                if not used_recovery:
                    state["jobs"][name] = "pending"
        if live and state.get("reason") == "provider reported quota exhaustion":
            require(
                quota is not None
                and instant(quota["at"]) > instant(state["paused_at"])
                and instant(quota["reset_at"]) > datetime.now(timezone.utc)
                and quota["exclusive"]
                and quota["used_percent"] < 100,
                "provide a fresh quota observation after the reset",
            )
            for name, status in state["jobs"].items():
                if status == "quota_limited":
                    count = sum(a["task"] == name for a in state["attempts"])
                    if count < project.manifest["config"].get("max_attempts", 1):
                        state["jobs"][name] = "pending"
        (folder / "cancel").unlink(missing_ok=True)
        begin = time.monotonic()
        deadline = begin + max(0, project.settings["seconds"] - state["elapsed_seconds"])
        ended = Event()
        previous_term = signal.signal(signal.SIGTERM, lambda *_: ended.set())
        state.update(
            status="running", reason=None, segment_started=runner.now(), segment_elapsed_seconds=0.0
        )

        def stop():
            if ended.is_set() or (folder / "cancel").exists():
                return "cancelled"
            if time.monotonic() >= deadline:
                return "budget_timeout"
            return None

        def save():
            state["segment_elapsed_seconds"] = time.monotonic() - begin
            write_json(path, state)

        save()
        try:
            fresh_verdicts = schedule(
                project, folder, state, stop, save, ended, deadline, quota, safety
            )
            if all(status == "verified" for status in state["jobs"].values()):
                state["integration"] = integrate(project, folder, state, stop, fresh_verdicts)
                state["status"] = state["integration"]["status"]
            elif state["reason"] == "provider reported quota exhaustion":
                state.update(status="paused", paused_at=runner.now())
            elif stop() == "cancelled":
                state.update(status="cancelled", reason="cancellation requested")
            elif state["reason"] or stop():
                state.update(status="paused", reason=state["reason"] or stop())
            else:
                state.update(status="failed", reason="failed worker or unresolved dependency")
        except KeyboardInterrupt:
            state.update(status="cancelled", reason="interrupt")
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            state["elapsed_seconds"] += time.monotonic() - begin
            save()
        return state


def schedule(project, folder, state, stop, save, ended, deadline, quota, safety):
    config = project.manifest["config"]
    limits = project.settings
    workers = config.get("concurrency", 1) if state["mode"] == "parallel" else 1
    if limits["tokens"] is not None or state["live"] and limits["quota"]:
        workers = (
            1  # Account for one active turn and require a fresh quota reading between launches.
        )
    active = {}
    fresh_verdicts = []
    last_checkpoint = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            while True:
                blocked = state["reason"] == "provider reported quota exhaustion"
                for name in project.order:
                    if len(active) >= workers or stop() or blocked:
                        break
                    if state["jobs"][name] != "pending":
                        continue
                    job = project.jobs[name]
                    incoming = ancestors(project, name)
                    if any(state["jobs"][parent] != "verified" for parent in incoming):
                        continue
                    state["reason"] = admission(project, state, deadline, quota)
                    if state["reason"]:
                        break
                    try:
                        baseline = merge(project, folder, state, incoming)
                    except Conflict:
                        state["jobs"][name] = "conflict"
                        save()
                        continue
                    tier, name_of_profile = route(project, state, name)
                    profile = project.profiles[name_of_profile]
                    if state["live"] and quota is not None:
                        state["last_quota_at"] = quota["at"]
                    entry = {
                        "id": uuid4().hex,
                        "task": name,
                        "profile": name_of_profile,
                        "tier": tier,
                        "status": "running",
                        "tokens": None,
                        "recovery": any(
                            a["task"] == name and a["status"] in {"lost", "cancelled"}
                            for a in state["attempts"]
                        ),
                    }
                    state["attempts"].append(entry)
                    state["jobs"][name] = "running"
                    save()
                    notes = [
                        config["objective"],
                        project.roles.get(job.get("role"), ""),
                        limits["knowledge"] or "",
                    ]
                    future = pool.submit(
                        runner.attempt,
                        job["task"],
                        profile,
                        name_of_profile,
                        (baseline, job["grader"], job["answer"]),
                        runs=folder / "workers",
                        run_id=entry["id"],
                        stop=stop,
                        idle=limits["idle_seconds"],
                        live=state["live"],
                        overages_off=state["live"],
                        workflow=job.get("workflow", "auto"),
                        role="\n".join(filter(None, notes)),
                        external=project.external,
                        safety=safety[name_of_profile if state["live"] else "fake"],
                    )
                    active[future] = entry
                if not active:
                    break
                ready, _ = wait(active, timeout=0.25, return_when=FIRST_COMPLETED)
                if time.monotonic() - last_checkpoint >= 1:
                    save()
                    last_checkpoint = time.monotonic()
                for future in ready:
                    entry = active.pop(future)
                    exc = future.exception()
                    limited = close_attempt(folder, state, entry, str(exc) if exc else None)
                    if limited:
                        state["jobs"][entry["task"]] = "quota_limited"
                        state["reason"] = "provider reported quota exhaustion"
                    elif may_retry(project, state, entry):
                        state["jobs"][entry["task"]] = "pending"
                    elif exc is None and entry["status"] == "verified":
                        receipt = future.result()
                        verdict = receipt["verification"]
                        if (
                            receipt["id"] == entry["id"]
                            and receipt["status"] == verdict["status"] == "verified"
                            and not receipt["scope_violations"]
                            and verdict.get("key") is not None
                        ):
                            fresh_verdicts.append((entry["id"], verdict))
                    save()
        except BaseException:
            ended.set()
            raise
    return fresh_verdicts


def usage(folder):
    state = inspect(folder)
    names = {a["profile"] for a in state["attempts"]}
    rows = {r["id"]: r for r in report.load_records(folder / "workers", names)}
    attempts = [
        rows.get(a["id"], {"status": a["status"], "telemetry": None, "seconds": None})
        for a in state["attempts"]
    ]
    return {
        "reserved_attempts": len(attempts),
        "checkpoint_seconds": state["elapsed_seconds"],
        "resources": report.summary(attempts),
    }
