"""Verify a byte snapshot, never the original mutable agent directory."""

import json
import os
import platform
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

from .config import Invalid, digest, fixture_digest, grader_bytes
from .process import execute
from .providers import CLEAN, PYTHON
from .workspace import materialize

SANDBOX = "/usr/bin/sandbox-exec"
DRIVER = """import sys
sys.path.append("submission")
exec(compile(open("grader.py", "rb").read(), "grader.py", "exec"))
print("HARNESS_CHECKS_PASSED")
"""
PROBE = """import ast, csv, datetime, json, pathlib, socket
try:
    pathlib.Path("write-test").write_text("test")
except PermissionError:
    pass
else:
    raise SystemExit(1)
try:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
except PermissionError:
    pass
else:
    raise SystemExit(1)
"""


def restricted(root):
    interpreter = Path(sys.executable).resolve()
    framework = Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python"
    if framework.is_file():
        interpreter = framework.resolve()
    roots = {
        root.resolve(),
        Path(sysconfig.get_path("stdlib")).resolve(),
        Path(sys.base_prefix).resolve(),
        Path("/System"),
        Path("/usr/lib"),
        Path("/usr/share"),
        Path("/private/var/db/timezone"),
    }
    reads = " ".join(f"(subpath {json.dumps(str(p))})" for p in sorted(roots))
    binary = json.dumps(str(interpreter))
    policy = f"""(version 1)
(deny default)
(allow process-exec (literal {binary}))
(allow sysctl-read)
(allow file-read-metadata)
(allow file-map-executable file-read* (literal "/") {reads} (literal {binary}) (literal "/dev/null") (literal "/dev/urandom"))
"""
    return [SANDBOX, "-p", policy, str(interpreter), *PYTHON[1:]]


def sandbox_available():
    if sys.platform != "darwin" or not os.path.isfile(SANDBOX):
        return False
    with tempfile.TemporaryDirectory(prefix="harness-probe-") as tmp:
        try:
            probe = subprocess.run(
                restricted(Path(tmp)) + ["-c", PROBE],
                env=CLEAN,
                cwd=tmp,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=5,
            )
            return probe.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False


def verification_key(task, files, grader, *, sandbox, trusted_fake, supervised):
    """Identify the staged bytes and local execution contract for verdict reuse."""
    if not (sandbox or trusted_fake) or digest(grader) != task["grader_sha256"]:
        return None
    # The sandbox applies the same rules to each private staging directory.
    prefix = restricted(Path("/harness-verification-root")) if sandbox else PYTHON
    # Both prefixes end in the Python interpreter and its isolated-mode flags.
    binaries = [prefix[-len(PYTHON)]]
    if sandbox:
        binaries.append(prefix[0])
    try:
        executable_identity = {}
        for binary in binaries:
            resolved = Path(binary).resolve(strict=True)
            info = resolved.stat()
            executable_identity[binary] = [
                str(resolved),
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            ]
    except OSError:
        return None
    environment = {
        "command": prefix,
        "sandbox": sandbox,
        "executables": executable_identity,
        "python_version": sys.version,
        "platform": platform.uname(),
        "env": CLEAN,
        "driver": DRIVER,
        "timeout_seconds": task["verification_timeout_seconds"],
        "supervised": supervised,
    }
    return {
        "snapshot_sha256": fixture_digest(files),
        "grader_sha256": task["grader_sha256"],
        "environment_sha256": digest(json.dumps(environment, sort_keys=True).encode()),
    }


def verify(
    task, files, grader, run_dir, *, trusted_fake=False, sandbox=False, external=False, stop=None
):
    try:
        if digest(grader) != task["grader_sha256"] or (
            not external and grader_bytes(task) != grader
        ):
            raise Invalid("grader changed")
    except (Invalid, OSError):
        return {"status": "verification_unavailable", "detail": "grader integrity failure"}
    if not sandbox and not trusted_fake:
        return {"status": "verification_unavailable", "detail": "no restricted environment"}
    key = verification_key(
        task, files, grader, sandbox=sandbox, trusted_fake=trusted_fake, supervised=stop is not None
    )
    with tempfile.TemporaryDirectory(prefix="harness-grade-") as tmp:
        root = Path(tmp)
        (root / "grader.py").write_bytes(grader)
        materialize(root / "submission", files)
        prefix = restricted(root) if sandbox else PYTHON
        proc = execute(
            prefix + ["-c", DRIVER],
            root,
            CLEAN,
            b"",
            task["verification_timeout_seconds"],
            run_dir / "grader.stdout",
            run_dir / "grader.stderr",
            stop=stop,
        )
    reason = proc["reason"]
    if reason in ("timeout", "budget_timeout"):
        status = "timeout"
    elif reason == "cancelled":
        status = "cancelled"
    elif reason in ("launch_error", "interrupted"):
        status = "verification_unavailable"
    elif reason == "exited" and (run_dir / "grader.stdout").read_bytes().splitlines()[-1:] == [
        b"HARNESS_CHECKS_PASSED"
    ]:
        status = "verified"
    else:
        status = "verification_failed"
    return {
        "status": status,
        "process": proc,
        "isolation": "macOS sandbox-exec" if sandbox else "pinned fake only",
        "detail": None if status == "verified" else f"{reason}, see grader.stderr",
        "key": key if status == "verified" else None,
    }
