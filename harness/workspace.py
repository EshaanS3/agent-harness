"""Capture a submission as inert bytes. Never run Git in an agent-controlled tree."""

import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path


class ScopeError(Exception):
    pass


def materialize(root, files):
    for name, data in files.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        dest.chmod(0o644)


def capture(root):
    files, executable, violations = {}, set(), []
    if root.is_symlink() or not root.is_dir():
        raise ScopeError("workspace replaced or missing")

    pending = [root]
    entries = 0
    while pending:
        folder = pending.pop()
        for path in folder.iterdir():
            entries += 1
            if entries > 500:
                raise ScopeError("too many workspace entries")
            name = path.relative_to(root).as_posix()
            info = path.lstat()
            if path.name.lower().startswith(".git") or not re.fullmatch(
                r"[A-Za-z0-9._ -]+", path.name
            ):
                violations.append(name)
            elif stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                violations.append(name)
            else:
                if info.st_size > 2_000_000 or len(files) >= 200:
                    raise ScopeError("oversized submission")
                files[name] = path.read_bytes()
                if info.st_mode & 0o111:
                    executable.add(name)
    return files, executable, violations


def diff(baseline, files, executable):
    # One private index, never a commit, with no user filters, hooks or ignore rules.
    with tempfile.TemporaryDirectory(prefix="harness-diff-") as tmp:
        root = Path(tmp)
        env = {
            "PATH": os.defpath,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
        }

        def git(*args, cwd=root):
            return subprocess.run(
                ["git", "--git-dir", str(root / ".git"), *args],
                env=env,
                cwd=cwd,
                check=True,
                capture_output=True,
                timeout=10,
            ).stdout

        git("init", "-q", "--template=")

        def make_tree(name, contents, modes):
            staging = root / name
            staging.mkdir()
            materialize(staging, contents)
            for path in modes:
                (staging / path).chmod(0o755)
            git("read-tree", "--empty")
            git("--work-tree", str(staging), "add", "-f", "--all", "--", cwd=staging)
            return git("write-tree").strip().decode()

        old = make_tree("before", baseline, set())
        new = make_tree("after", files, executable)
        return git("diff", "--binary", "--no-renames", old, new, "--")


def inspect(root, baseline, allowed, output, *, allow_executable=True):
    files, executable, violations = capture(root)
    changed = {p for p in baseline.keys() | files.keys() if baseline.get(p) != files.get(p)}
    changed.update(executable)
    changed.update(violations)
    violations = set(violations) | (changed - set(allowed))
    if not allow_executable:
        violations.update(executable)
    violations = sorted(violations)
    output.write_bytes(diff(baseline, files, executable))
    return files, sorted(changed), violations
