"""Run one bounded child, with partial stdout/stderr even on interruption."""

import os
import signal
import subprocess
import sys
import time


def stop_group(child):
    if os.name != "posix":
        child.kill()
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(child.pid, sig)
            except ProcessLookupError:
                break
            except PermissionError:
                # macOS can return EPERM for a group containing only zombies.
                if child.poll() is None:
                    child.kill()
                break
            if sig == signal.SIGTERM:
                try:
                    child.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
    child.wait()


def execute(command, cwd, env, payload, timeout, stdout, stderr, *, stop=None, idle=None):
    start = time.monotonic()
    if stop is not None and os.name == "posix":
        command = [sys.executable, "-I", "-B", "-S", __file__, str(os.getpid()), *command]
    code, reason = None, "launch_error"
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            child = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
        except OSError as exc:
            err.write(str(exc).encode())
        else:
            try:
                if stop is None and idle is None:
                    child.communicate(payload, timeout=timeout)
                    reason = "exited" if child.returncode == 0 else "nonzero_exit"
                else:
                    last_progress, size = start, 0
                    while True:
                        now = time.monotonic()
                        bytes_written = (
                            os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size
                        )
                        if bytes_written != size:
                            last_progress, size = now, bytes_written
                        reason = stop() if stop else None
                        if reason:
                            break
                        if idle is not None and now - last_progress >= idle:
                            reason = "idle_timeout"
                            break
                        remaining = start + timeout - now
                        if remaining <= 0:
                            reason = "timeout"
                            break
                        try:
                            child.communicate(payload, timeout=min(0.2, remaining))
                            reason = "exited" if child.returncode == 0 else "nonzero_exit"
                            break
                        except subprocess.TimeoutExpired:
                            payload = None  # communicate retains the unsent input internally

            except subprocess.TimeoutExpired:
                reason = "timeout"
            except KeyboardInterrupt:
                reason = "interrupted"
            finally:
                # Descendants can outlive even a successful leader.
                if os.name == "posix" or child.poll() is None:
                    stop_group(child)
                child.stdin.close()
                code = child.returncode
    return {"exit_code": code, "reason": reason, "seconds": time.monotonic() - start}


def supervise(parent, command):
    """Reap local children even when the scheduler disappears without a signal handler."""
    if os.getppid() != parent:
        return 125
    try:
        child = subprocess.Popen(command)
    except OSError as exc:
        print(f"Cannot launch worker: {exc}", file=sys.stderr)
        return 126
    while True:
        if os.getppid() != parent:
            os.killpg(os.getpgrp(), signal.SIGKILL)
        try:
            status = child.wait(timeout=0.2)
            return status if status >= 0 else 128 - status
        except subprocess.TimeoutExpired:
            continue


if __name__ == "__main__":
    raise SystemExit(supervise(int(sys.argv[1]), sys.argv[2:]))
