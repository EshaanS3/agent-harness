import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "held-out-inventory"


class InventoryEvaluation(unittest.TestCase):
    def test_prepared_plan_is_balanced_and_rejects_changes(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name) / "inventory"
            command = [sys.executable, str(EXAMPLE / "evaluate.py")]

            def invoke(*args):
                return subprocess.run([*command, *args], capture_output=True, text=True, timeout=15)

            prepared = invoke("prepare", str(directory))
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            plan = json.loads(prepared.stdout)
            self.assertEqual(
                [entry["variant"] for entry in plan["schedule"]],
                ["vanilla", "guided", "guided", "vanilla"],
            )
            self.assertEqual(plan["max_live_attempts"], 12)
            workers = []
            for profile in ("vanilla", "guided"):
                spec = json.loads((directory / f"{profile}.json").read_text())
                self.assertEqual(spec["profiles"], {"evaluation-default": {"provider": "codex"}})
                for task in spec["tasks"]:
                    self.assertEqual(
                        task.pop("workflow"), "vanilla" if profile == "vanilla" else "auto"
                    )
                workers.append(spec)
            self.assertEqual(*workers)
            guarded = invoke("run", str(directory), "--live")
            self.assertEqual(guarded.returncode, 2)
            self.assertIn("--overages-off", guarded.stderr)
            path = directory / "guided.json"
            spec = json.loads(path.read_text())
            spec["tasks"][0]["workflow"] = "vanilla"
            path.write_text(json.dumps(spec))
            changed = invoke("plan", str(directory))
            self.assertEqual(changed.returncode, 2)
            self.assertIn("frozen case", changed.stderr)

    def test_paired_meter_requires_comparable_reset_windows(self):
        with patch.object(sys, "path", [str(EXAMPLE), *sys.path]):
            evaluate = runpy.run_path(str(EXAMPLE / "evaluate.py"))
        meter = evaluate["meter"]
        start = "2026-01-01T00:00:00+00:00"
        end = "2026-01-01T00:05:00+00:00"
        resets = int(datetime(2026, 1, 1, 3, tzinfo=timezone.utc).timestamp())

        def snapshot(at, amount, reset=resets):
            raw = {
                "rateLimits": {
                    "limitId": "codex",
                    "primary": {
                        "usedPercent": amount,
                        "windowDurationMins": 300,
                        "resetsAt": reset,
                    },
                }
            }
            return {"at": at, "windows": meter.windows(raw)}

        def observe(label, before, after):
            return {
                "round": 1,
                "variant": label,
                "allowance": {
                    "intervals": {"before": before, "deltas": meter.deltas(before, after)}
                },
            }

        vanilla = observe("vanilla", snapshot(start, 21), snapshot(end, 24))
        guided = observe("guided", snapshot(start, 24), snapshot(end, 26))
        pairs = evaluate["compare_allowance"]([vanilla, guided])
        self.assertEqual(pairs[0]["account_delta_pp"], {"vanilla": 3, "guided": 2})
        new_window = observe(
            "guided", snapshot(start, 2, resets + 60), snapshot(end, 3, resets + 60)
        )
        self.assertIsNone(
            evaluate["compare_allowance"]([vanilla, new_window])[0]["account_delta_pp"]
        )
        reset_during_run = meter.deltas(snapshot(start, 24), snapshot(end, 0, resets + 60))
        self.assertIsNone(reset_during_run["codex/primary"]["account_delta_pp"])
        counter_reversal = meter.deltas(snapshot(start, 24), snapshot(end, 5))
        self.assertEqual(counter_reversal["codex/primary"]["excluded"], "counter decreased")
