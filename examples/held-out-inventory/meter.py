"""Read ChatGPT allowance windows through the documented local Codex App Server."""

import json
import os
import selectors
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime

from harness import providers, runner

SOURCE = "Codex app-server account/rateLimits/read"


class MeterError(RuntimeError):
    pass


def windows(result):
    buckets = dict(result.get("rateLimitsByLimitId") or {})
    primary = result.get("rateLimits")
    if primary:
        buckets.setdefault(primary.get("limitId") or "codex", primary)
    observations = {}
    for bucket, group in sorted(buckets.items()):
        for slot in ("primary", "secondary"):
            value = group.get(slot) or {}
            used = value.get("usedPercent")
            if type(used) in (int, float) and 0 <= used <= 100:
                observations[f"{bucket}/{slot}"] = {
                    "bucket": bucket,
                    "slot": slot,
                    "duration_minutes": value.get("windowDurationMins"),
                    "reset_unix": value.get("resetsAt"),
                    "used_percent": used,
                }
    if not observations:
        raise MeterError("Codex returned no numerical allowance readings")
    return observations


def deltas(before, after):
    """Differences in account readings within the same bucket and reset window."""
    first = datetime.fromisoformat(before["at"]).timestamp()
    last = datetime.fromisoformat(after["at"]).timestamp()
    result = {}
    for key in sorted(before["windows"].keys() | after["windows"].keys()):
        a = before["windows"].get(key)
        b = after["windows"].get(key)
        reason = None
        if a is None or b is None:
            reason = "window missing"
        elif (
            type(a["reset_unix"]) is not int
            or not first <= last < a["reset_unix"]
            or a["reset_unix"] != b["reset_unix"]
            or not a["duration_minutes"]
            or a["duration_minutes"] != b["duration_minutes"]
        ):
            reason = "window changed or reset unverifiable"
        elif a["used_percent"] > b["used_percent"]:
            reason = "counter decreased"
        result[key] = {
            "account_delta_pp": None if reason else b["used_percent"] - a["used_percent"],
            "excluded": reason,
        }
    return result


class Meter:
    def __init__(self, child):
        self.child = child
        self.buffer = b""
        self.counter = 0

    def send(self, message):
        self.child.stdin.write(json.dumps(message).encode() + b"\n")
        self.child.stdin.flush()

    def request(self, method, params=None):
        self.counter += 1
        self.send({"method": method, "id": self.counter, **({"params": params} if params else {})})
        until = time.monotonic() + 18
        with selectors.DefaultSelector() as selector:
            selector.register(self.child.stdout, selectors.EVENT_READ)
            while time.monotonic() < until:
                while b"\n" in self.buffer:
                    line, self.buffer = self.buffer.split(b"\n", 1)
                    if not line:
                        continue
                    reply = json.loads(line)
                    if reply.get("id") != self.counter or "method" in reply:
                        continue
                    if "result" not in reply:
                        raise MeterError(f"app-server rejected {method}")
                    return reply["result"]
                if not selector.select(max(0, until - time.monotonic())):
                    break
                chunk = os.read(self.child.stdout.fileno(), 65536)
                if not chunk:
                    raise MeterError("app-server closed")
                self.buffer += chunk
        raise MeterError(f"{method} timed out")

    def snapshot(self):
        for attempt in range(2):
            try:
                requested_at = runner.now()
                values = windows(self.request("account/rateLimits/read"))
                return {
                    "source": SOURCE,
                    "requested_at": requested_at,
                    "at": runner.now(),
                    "windows": values,
                }
            except (MeterError, OSError, ValueError):
                if attempt == 1:
                    raise
                time.sleep(2)


@contextmanager
def open_meter(executable, directory):
    command = [
        executable,
        "--no-daemon",
        "app-server",
        "--stdio",
        "-c",
        'forced_login_method="chatgpt"',
        "-c",
        'model_provider="openai"',
        "-c",
        "analytics.enabled=false",
    ]
    with subprocess.Popen(
        command,
        cwd=directory,
        env=providers.codex_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            meter = Meter(child)
            meter.request(
                "initialize",
                {
                    "clientInfo": {
                        "name": "local_agent_harness_meter",
                        "title": "Local Harness Allowance Meter",
                        "version": "1.0.0",
                    }
                },
            )
            meter.send({"method": "initialized", "params": {}})
            account = meter.request("account/read", {"refreshToken": False}).get("account")
            if not account or account.get("type") != "chatgpt":
                raise MeterError("app-server did not confirm ChatGPT authentication")
            yield meter
        finally:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
