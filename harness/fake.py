"""Trusted offline stand-in invoked via isolated Python. All counters are synthetic."""

import json
import sys
from pathlib import Path


def emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}), flush=True)


def main():
    request = json.load(sys.stdin)
    emit("thread.started", thread_id="synthetic", model="fake")
    emit("turn.started")
    if request["scenario"] == "reference":
        Path(request["target"]).write_text(request["source"], encoding="utf-8")
        emit("item.completed", item={"id": "0", "type": "file_change"})
    emit(
        "turn.completed",
        usage={
            "input_tokens": 100,
            "cached_input_tokens": 40,
            "output_tokens": 25,
            "reasoning_output_tokens": 5,
        },
    )


if __name__ == "__main__":
    main()
