"""Only load local benchmark data. No arbitrary commands or caller-supplied paths."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path, PurePosixPath

DATA = Path(__file__).resolve().parent / "benchmarks"
NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")
TASK_KEYS = {
    "id",
    "fixture",
    "fixture_sha256",
    "prompt",
    "allowed_paths",
    "grader",
    "grader_sha256",
    "solution_sha256",
    "execution_timeout_seconds",
    "verification_timeout_seconds",
}


class Invalid(ValueError):
    status = "invalid_configuration"


class Unavailable(Invalid):
    status = "verification_unavailable"


def require(condition, message):
    if not condition:
        raise Invalid(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def read_json(path):
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=unique)
    except (OSError, ValueError) as exc:
        raise Invalid(f"cannot read valid JSON from {path.name}") from exc


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fixture_digest(files):
    manifest = {name: digest(data) for name, data in files.items()}
    return digest(json.dumps(manifest, sort_keys=True).encode())


def safe_path(name):
    return (
        isinstance(name, str)
        and name
        and PurePosixPath(name).as_posix() == name
        and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) for part in name.split("/"))
    )


def task_ids():
    return sorted(p.stem for p in (DATA / "tasks").glob("*.json"))


def task_config(name):
    require(NAME.fullmatch(name), "invalid task ID")
    task = read_json(DATA / "tasks" / f"{name}.json")
    require(
        isinstance(task, dict)
        and TASK_KEYS <= task.keys() <= TASK_KEYS | {"category", "difficulty"},
        "missing or unknown task fields",
    )
    require(task["id"] == name, "task ID mismatch")
    for key in ("grader", "fixture", "category", "difficulty"):
        value = task.get(key, "none")
        require(isinstance(value, str) and NAME.fullmatch(value), f"invalid {key}")
    for key in ("execution_timeout_seconds", "verification_timeout_seconds"):
        require(type(task[key]) is int and 1 <= task[key] <= 3600, f"invalid {key}")
    prompt = task["prompt"]
    require(isinstance(prompt, str) and prompt.strip() and "\0" not in prompt, "invalid prompt")
    paths = task["allowed_paths"]
    require(
        isinstance(paths, list)
        and paths
        and all(safe_path(p) for p in paths)
        and len(paths) == len(set(paths)),
        "invalid allowed paths",
    )
    for key in ("fixture_sha256", "grader_sha256", "solution_sha256"):
        require(
            isinstance(task[key], str) and re.fullmatch("[0-9a-f]{64}", task[key]), f"invalid {key}"
        )
    return task


def profile_config(name):
    profiles = read_json(DATA / "profiles.json")
    require(
        isinstance(profiles, dict) and NAME.fullmatch(name) and name in profiles, "unknown profile"
    )
    return validate_profile(profiles[name])


def validate_profile(p):
    require(isinstance(p, dict), "invalid profile")
    if p.get("provider") == "fake":
        require(
            set(p) == {"provider", "scenario"} and p["scenario"] in ("reference", "unchanged"),
            "invalid fake settings",
        )
    else:
        require(
            p.get("provider") == "codex" and p.keys() <= {"provider", "model", "reasoning_effort"},
            "unsupported provider or override",
        )
        if "model" in p:
            require(
                isinstance(p["model"], str)
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", p["model"]),
                "invalid model",
            )
        if "reasoning_effort" in p:
            require(
                p["reasoning_effort"] in ("low", "medium", "high", "xhigh"),
                "invalid reasoning effort",
            )
    return p


def pinned(path, expected):
    require(not path.is_symlink() and path.is_file(), f"missing or unsafe {path.name}")
    data = path.read_bytes()
    require(digest(data) == expected, f"integrity mismatch for {path.name}")
    return data


def grader_bytes(task):
    return pinned(DATA / "graders" / (task["grader"] + ".py"), task["grader_sha256"])


def inputs(task):
    root = DATA / "fixtures" / task["fixture"]
    require(root.is_dir() and not root.is_symlink(), "invalid fixture")
    files = {}
    for path in root.iterdir():
        if path.name == "__pycache__" and path.is_dir() and not path.is_symlink():
            continue
        require(
            safe_path(path.name) and not path.is_symlink() and path.is_file(),
            "unexpected fixture entry",
        )
        files[path.name] = path.read_bytes()
    require(files and fixture_digest(files) == task["fixture_sha256"], "fixture mismatch")
    grader = grader_bytes(task)
    solution = pinned(DATA / "solutions" / (task["grader"] + ".py"), task["solution_sha256"])
    return files, grader, solution


def write_json(path, data):
    """Publish a complete receipt/checkpoint even if interrupted mid-write."""
    fd, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
