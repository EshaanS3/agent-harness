"""Validate the project contract and load only explicitly pinned inputs."""

import os
import re
import subprocess
from dataclasses import dataclass

from . import workflows
from .config import (
    NAME,
    digest,
    fixture_digest,
    inputs,
    pinned,
    read_json,
    require,
    safe_path,
    task_config,
    validate_profile,
)

DEFAULT_PROFILES = {
    "economy": {"provider": "codex", "reasoning_effort": "low"},
    "balanced": {"provider": "codex"},
    "intensive": {"provider": "codex", "reasoning_effort": "high"},
}
FAKES = {
    "fake": {"provider": "fake", "scenario": "reference"},
    "fake-broken": {"provider": "fake", "scenario": "unchanged"},
}
BUDGET = {"attempts": 12, "seconds": 900, "tokens": None, "idle_seconds": 120, "quota": None}


def identifier(value):
    return isinstance(value, str) and NAME.fullmatch(value)


def fields(value, required, optional=()):
    return isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(
        optional
    )


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def nonblank(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def file_ref(root, ref):
    require(fields(ref, ("path", "sha256")) and safe_path(ref["path"]), "invalid file reference")
    path = root / ref["path"]
    require(path.resolve().is_relative_to(root), "file reference leaves project")
    require(
        isinstance(ref["sha256"], str) and re.fullmatch("[0-9a-f]{64}", ref["sha256"]),
        "invalid file digest",
    )
    require(path.is_file() and path.stat().st_size <= 2_000_000, "missing or oversized input file")
    return pinned(path, ref["sha256"])


def read_source(root, source):
    require(fields(source, ("revision", "paths")), "invalid Git source")
    rev, paths = source["revision"], source["paths"]
    require(
        isinstance(rev, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", rev),
        "source revision must be a full commit hash",
    )
    require(
        isinstance(paths, list)
        and 1 <= len(paths) <= 200
        and all(safe_path(path) for path in paths)
        and len(set(paths)) == len(paths),
        "invalid source path list",
    )
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }

    def git(*args):
        result = subprocess.run(
            ["git", "-c", "protocol.allow=never", "--literal-pathspecs", *args],
            cwd=root,
            env=env,
            capture_output=True,
            timeout=10,
        )
        require(result.returncode == 0, "cannot read pinned Git source")
        return result.stdout

    require(git("cat-file", "-t", rev) == b"commit\n", "source revision must name a commit")
    entries = {}
    for entry in git("ls-tree", "-r", "-z", rev, "--", *paths).split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            mode, kind, oid = meta.split()
            name = path.decode()
            require(
                name in paths and mode == b"100644" and kind == b"blob",
                "source paths must name regular non-executable files",
            )
            entries[name] = oid.decode()
    require(set(entries) == set(paths), "source paths missing from pinned revision")
    files = {}
    for name, oid in entries.items():
        require(int(git("cat-file", "-s", oid)) <= 2_000_000, f"source file too large: {name}")
        files[name] = git("cat-file", "blob", oid)
    return files


@dataclass
class Project:
    manifest: dict
    settings: dict
    baseline: dict
    jobs: dict
    order: list
    integration: dict
    integration_grader: bytes
    roles: dict
    profiles: dict
    external: bool


def load(path):
    root = path.resolve().parent
    spec = read_json(path)
    require(
        fields(
            spec,
            ("objective", "tasks", "integration"),
            (
                "source",
                "profiles",
                "roles",
                "budget",
                "concurrency",
                "max_attempts",
                "knowledge",
                "mode",
                "routing",
            ),
        ),
        "invalid project fields",
    )
    require(nonblank(spec["objective"]) and len(spec["objective"]) <= 1200, "invalid objective")
    workflows.validate_routing(spec.get("routing", {}))
    external = "source" in spec
    baseline = read_source(root, spec["source"]) if external else None
    settings = {**BUDGET, **spec.get("budget", {})}
    require(settings.keys() == BUDGET.keys(), "unknown budget option")
    for key, maximum in (("attempts", 1000), ("seconds", 86400)):
        require(integer(settings[key], 1, maximum), f"invalid {key} budget")
    for key, maximum in (("tokens", 10**10), ("idle_seconds", 3600)):
        require(
            settings[key] is None or integer(settings[key], 1, maximum), f"invalid {key} budget"
        )
    quota = settings["quota"]
    if quota is not None:
        require(
            fields(quota, ("bucket", "window", "max_used_percent", "max_age_seconds"))
            and all(nonblank(quota[k]) for k in ("bucket", "window"))
            and integer(quota["max_used_percent"], 1, 100)
            and integer(quota["max_age_seconds"], 1, 3600),
            "invalid quota admission policy",
        )
    require(integer(spec.get("concurrency", 1), 1, 8), "invalid concurrency")
    require(integer(spec.get("max_attempts", 1), 1, 2), "max_attempts must be 1 or 2")
    require(spec.get("mode", "single") in ("single", "parallel"), "invalid execution mode")
    knowledge = spec.get("knowledge")
    if knowledge:
        knowledge = file_ref(root, knowledge).decode()
        require(len(knowledge) <= 4000, "project knowledge exceeds 4000 characters")
    profiles = {**DEFAULT_PROFILES, **FAKES}
    for name, row in spec.get("profiles", {}).items():
        require(identifier(name), "invalid profile name")
        profiles[name] = validate_profile(row)
    roles = spec.get("roles", {})
    for name, value in roles.items():
        require(identifier(name) and nonblank(value) and len(value) <= 600, "invalid role")
    jobs = {}
    require(isinstance(spec["tasks"], list) and 0 < len(spec["tasks"]) <= 200, "invalid task list")
    for entry in spec["tasks"]:
        require(
            fields(
                entry,
                ("id",),
                (
                    "benchmark",
                    "task",
                    "depends_on",
                    "priority",
                    "role",
                    "workflow",
                    "risk",
                    "profile",
                    "fake_profile",
                ),
            ),
            "invalid project task fields",
        )
        name = entry["id"]
        require(identifier(name) and name not in jobs, "invalid or duplicate project task ID")
        if external:
            require("benchmark" not in entry, "Git projects require custom task contracts")
            task, grader, answer = read_custom(root, entry.get("task"), name, baseline)
        else:
            require(
                "task" not in entry and identifier(entry.get("benchmark")),
                "fixture projects require packaged benchmarks",
            )
            task = task_config(entry["benchmark"])
            original, grader, answer = inputs(task)
            require(baseline is None or baseline == original, "project fixtures must match")
            baseline = original
        dependencies = entry.get("depends_on", [])
        require(
            isinstance(dependencies, list)
            and all(identifier(v) for v in dependencies)
            and len(set(dependencies)) == len(dependencies),
            "invalid dependencies",
        )
        require(integer(entry.get("priority", 0), -100, 100), "invalid priority")
        require(entry.get("role") is None or entry["role"] in roles, "unknown role")
        workflows.workflow(task, entry.get("workflow", "auto"))
        workflows.level(task, entry.get("risk", "auto"))
        for key, expected in (("profile", "codex"), ("fake_profile", "fake")):
            if key in entry:
                require(
                    entry[key] in profiles and profiles[entry[key]]["provider"] == expected,
                    f"invalid {key}",
                )
        jobs[name] = {
            **entry,
            "task": task,
            "grader": grader,
            "answer": answer,
            "depends_on": dependencies,
        }
    for name, job in jobs.items():
        require(
            name not in job["depends_on"] and set(job["depends_on"]) <= jobs.keys(),
            f"invalid dependency for {name}",
        )
    order = []
    remaining = set(jobs)
    while remaining:
        ready = [name for name in remaining if set(jobs[name]["depends_on"]) <= set(order)]
        require(ready, "dependency cycle")
        ready.sort(key=lambda v: (-jobs[v].get("priority", 0), v))
        name = ready[0]
        order.append(name)
        remaining.remove(name)
    integration = spec["integration"]
    require(
        fields(integration, ("criteria", "grader"), ("timeout",))
        and nonblank(integration["criteria"])
        and integer(integration.get("timeout", 10), 1, 3600),
        "invalid integration contract",
    )
    grader = file_ref(root, integration["grader"])
    contract = {
        "grader_sha256": digest(grader),
        "verification_timeout_seconds": integration.get("timeout", 10),
    }
    require(
        all(profiles[key]["provider"] == "codex" for key in DEFAULT_PROFILES),
        "routing levels must be Codex profiles",
    )
    # Pin actual validated defaults, task versions, and knowledge for resumability.
    manifest = {
        "config": spec,
        "profiles": profiles,
        "fixture_sha256": fixture_digest(baseline),
        "tasks": {key: item["task"] for key, item in jobs.items()},
        "knowledge": digest((knowledge or "").encode()),
    }
    settings["knowledge"] = knowledge
    return Project(
        manifest, settings, baseline, jobs, order, contract, grader, roles, profiles, external
    )


def read_custom(root, value, name, baseline):
    require(
        fields(
            value,
            ("prompt", "allowed_paths", "grader"),
            ("category", "difficulty", "answer", "timeout", "verification_timeout"),
        ),
        "invalid custom task",
    )
    paths = value["allowed_paths"]
    require(
        nonblank(value["prompt"])
        and isinstance(paths, list)
        and paths
        and all(safe_path(path) for path in paths)
        and len(set(paths)) == len(paths),
        "invalid custom prompt or paths",
    )
    require(
        integer(value.get("timeout", 300), 1, 3600)
        and integer(value.get("verification_timeout", 10), 1, 3600),
        "invalid timeout",
    )
    grader = file_ref(root, value["grader"])
    answer = file_ref(root, value["answer"]) if "answer" in value else None
    require(answer is None or len(paths) == 1, "a fake answer needs exactly one target")
    task = {
        "id": name,
        "prompt": value["prompt"],
        "allowed_paths": paths,
        "fixture": "git",
        "category": value.get("category", "implementation"),
        "difficulty": value.get("difficulty", "none"),
        "fixture_sha256": fixture_digest(baseline),
        "grader_sha256": digest(grader),
        "solution_sha256": digest(answer) if answer is not None else None,
        "execution_timeout_seconds": value.get("timeout", 300),
        "verification_timeout_seconds": value.get("verification_timeout", 10),
    }
    require(
        identifier(task["category"]) and identifier(task["difficulty"]),
        "invalid category or difficulty",
    )
    return task, grader, answer
