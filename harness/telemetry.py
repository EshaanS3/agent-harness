"""Normalize Codex exec JSONL, never adding overlapping token categories."""

import json
import re
from collections import Counter

from .config import unique

COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
TOOLS = {
    "command_execution",
    "file_change",
    "web_search",
    "mcp_tool_call",
    "collab_tool_call",
    "tool_call",
    "dynamic_tool_call",
    "image_generation",
    "image_view",
}


def reject_constant(value):
    raise ValueError("non-JSON number")


def parse(path, synthetic=False):
    totals, tools, unknown = Counter(), Counter(), Counter()
    errors, missing, seen = [], set(), set()
    observed = {"model": None, "reasoning_effort": None}
    started, turns, failed = False, 0, False
    quota_limited = False
    commands = Counter()
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            try:
                event = json.loads(line, object_pairs_hook=unique, parse_constant=reject_constant)
                if (
                    not isinstance(event, dict)
                    or not isinstance(event.get("type"), str)
                    or not event["type"]
                ):
                    raise ValueError
            except (ValueError, RecursionError):
                errors.append(f"line {number}: invalid event")
                continue
            kind = event["type"]
            if kind in ("thread.started", "turn.started", "turn.completed"):
                for field in observed:
                    value = event.get(field)
                    if field == "reasoning_effort" and value is None:
                        value = event.get("model_reasoning_effort")
                    if isinstance(value, str) and value:
                        observed[field] = value
            if kind == "turn.started":
                if started:
                    errors.append(f"line {number}: nested turn")
                started = True
            elif kind == "turn.completed":
                if not started:
                    errors.append(f"line {number}: unexpected completion")
                    continue
                started = False
                turns += 1
                usage = event.get("usage")
                if usage is None:
                    usage = {}
                if not isinstance(usage, dict):
                    errors.append(f"line {number}: invalid usage")
                    usage = {}
                for key in COUNTERS:
                    value = usage.get(key)
                    if value is None:
                        missing.add(key)
                    elif type(value) is not int or value < 0:
                        errors.append(f"line {number}: invalid {key}")
                        missing.add(key)
                    else:
                        totals[key] += value
                for subset, total in (
                    ("cached_input_tokens", "input_tokens"),
                    ("reasoning_output_tokens", "output_tokens"),
                ):
                    if not missing.intersection((subset, total)) and usage[subset] > usage[total]:
                        errors.append(f"line {number}: {subset} exceeds {total}")
                        missing.add(subset)
            elif kind in ("error", "turn.failed"):
                failed = True
                detail = event.get("error", event)
                if isinstance(detail, dict):
                    message = detail.get("message", "")
                    if isinstance(message, str) and re.search(
                        r"usage limit|quota exhausted|usage quota|out of credits", message, re.I
                    ):
                        quota_limited = True
            elif kind in ("item.started", "item.completed"):
                item = event.get("item")
                if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                    errors.append(f"line {number}: invalid item")
                elif item["type"] in TOOLS:
                    identity = (item["type"], item.get("id"))
                    if not isinstance(identity[1], str):
                        errors.append(f"line {number}: missing tool id")
                    elif identity not in seen:
                        seen.add(identity)
                        tool = item["type"]
                        if tool == "tool_call" and isinstance(item.get("tool"), str):
                            tool += "." + item["tool"]
                        tools[tool] += 1
                        if tool == "command_execution" and isinstance(item.get("command"), str):
                            commands[item["command"]] += 1
            elif kind not in ("thread.started", "item.updated"):
                unknown[kind] += 1
    if started or not turns:
        errors.append("incomplete turn or no completion")
    counts = {key: totals[key] if turns and key not in missing else None for key in COUNTERS}
    counts["uncached_input_tokens"] = (
        counts["input_tokens"] - counts["cached_input_tokens"]
        if None not in (counts["input_tokens"], counts["cached_input_tokens"])
        else None
    )
    return {
        "source": "synthetic" if synthetic else "codex exec --json",
        "semantics": "sum turn.completed usage; cached within input, reasoning within output",
        "observed": observed,
        "turns_completed": turns,
        "tokens": counts,
        "tool_calls": dict(tools) if turns or tools else None,
        "unknown_events": dict(unknown),
        "errors": errors,
        "provider_failed": failed,
        "quota_limited": quota_limited,
        "repeated_commands": sum(n - 1 for n in commands.values()),
        "complete": not errors and not failed,
    }
