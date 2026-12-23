import json
import tempfile
import unittest
from pathlib import Path

from harness import allowance, config, report, telemetry
from harness.runner import write_json

START = {"type": "turn.started"}
FINISH = {
    "type": "turn.completed",
    "usage": {
        "input_tokens": 40,
        "cached_input_tokens": 17,
        "output_tokens": 8,
        "reasoning_output_tokens": 2,
    },
}


class Events(unittest.TestCase):
    def trace(self, *events):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace"
            path.write_bytes(
                b"\n".join(e if isinstance(e, bytes) else json.dumps(e).encode() for e in events)
            )
            return telemetry.parse(path)

    def test_per_turn_subsets_items_and_observations(self):
        item = {"type": "command_execution", "id": "1"}
        row = self.trace(
            {"type": "thread.started", "model": "observed"},
            {**START, "model_reasoning_effort": "medium"},
            {"type": "item.started", "item": item},
            {"type": "item.completed", "item": item},
            {"type": "item.completed", "item": {"id": "2", "type": "file_change"}},
            {"type": "token_count", "usage": {"input_tokens": 600}},
            FINISH,
            START,
            FINISH,
        )
        self.assertTrue(row["complete"])
        self.assertEqual(
            row["tokens"],
            {
                "input_tokens": 80,
                "cached_input_tokens": 34,
                "uncached_input_tokens": 46,
                "output_tokens": 16,
                "reasoning_output_tokens": 4,
            },
        )
        self.assertEqual(row["observed"], {"model": "observed", "reasoning_effort": "medium"})
        self.assertEqual(row["tool_calls"], {"command_execution": 1, "file_change": 1})
        self.assertEqual(row["unknown_events"], {"token_count": 1})

    def test_missing_is_null_and_zero_retained(self):
        row = self.trace(
            START, FINISH, START, {"type": "turn.completed", "usage": {"input_tokens": 0}}
        )
        self.assertEqual(row["tokens"]["input_tokens"], 40)
        self.assertIsNone(row["tokens"]["cached_input_tokens"])
        self.assertIsNone(row["tokens"]["uncached_input_tokens"])
        self.assertIsNone(row["observed"]["model"])
        row = self.trace(START, {"type": "turn.completed"})
        self.assertTrue(all(value is None for value in row["tokens"].values()))
        self.assertIsNone(self.trace()["tool_calls"])

    def test_malformed_incomplete_duplicate_and_unknown(self):
        for line in (
            b'{"type":',
            b"\xff",
            b"null",
            b"[]",
            b'{"type":"a","type":"b"}',
            b"{}",
            FINISH,
            START,
            {"type": "item.started"},
        ):
            row = self.trace(START, FINISH, line)
            self.assertFalse(row["complete"])
            self.assertTrue(row["errors"])
            self.assertEqual(row["tokens"]["input_tokens"], 40)
        for events in (
            [],
            [START],
            [{"type": "future"}],
            [START, {"type": "turn.failed"}],
            [START, {"type": "error"}, FINISH],
        ):
            self.assertFalse(self.trace(*events)["complete"])

    def test_invalid_usage(self):
        for bad in (
            [],
            {"input_tokens": True},
            {"output_tokens": -1},
            {"input_tokens": 0, "cached_input_tokens": 1},
            {"output_tokens": 2, "reasoning_output_tokens": 3},
        ):
            self.assertFalse(
                self.trace(START, {"type": "turn.completed", "usage": bad})["complete"]
            )


BEFORE = {
    "at": "2026-01-01T10:00:00Z",
    "used_percent": 25,
    "source": "manual",
    "bucket": "common",
    "window": "5h",
    "reset_at": "2026-01-01T12:00:00Z",
    "exclusive": True,
}
AFTER = {**BEFORE, "at": "2026-01-01T10:03:00Z", "used_percent": 25.5}
ROW = {
    "id": "a" * 32,
    "started": "2026-01-01T10:00:30Z",
    "ended": "2026-01-01T10:02:30Z",
    "profile": "baseline",
    "requested": {"provider": "codex"},
    "status": "verified",
    "seconds": 120,
    "task_id": "t",
    "task_sha256": "pin",
    "telemetry": {"tokens": {**FINISH["usage"], "uncached_input_tokens": 23}, "complete": True},
    "runner_version": "test",
    "codex_version": None,
}


class Accounting(unittest.TestCase):
    def test_manual_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            folder = runs / ROW["id"]
            folder.mkdir()
            write_json(folder / "run.json", ROW)
            write_json(runs / "before", BEFORE)
            write_json(runs / "after", AFTER)
            allowance.attach(runs, ROW["id"], runs / "before", runs / "after")
            rows = report.load_records(runs, ["baseline"])
            quota = report.summary(rows)["allowance_percentage_points"]
            self.assertEqual(quota["total"], 0.5)
            with self.assertRaises(config.Invalid):
                allowance.attach(runs, ROW["id"], runs / "before", runs / "after")

    def test_confounded_and_invalid(self):
        other = {**ROW, "id": "b" * 32, "profile": "unrelated"}
        overlap = allowance.assess(ROW, BEFORE, AFTER, [ROW, other])
        self.assertIsNone(overlap["used_percentage_points"])
        self.assertIn("overlapping", overlap["confounded"])
        for change in (
            {"exclusive": False},
            {"used_percent": 5},
            {"window": "different"},
            {"bucket": "other"},
            {"reset_at": "2026-01-01T12:01:00Z"},
            {"at": "2026-01-01T12:03:00Z"},
            {"at": BEFORE["at"]},
            {"at": "2026-01-01T10:08:00Z"},
        ):
            invalid = allowance.assess(ROW, BEFORE, {**AFTER, **change})
            self.assertIsNotNone(invalid["confounded"])
            self.assertIsNone(invalid["used_percentage_points"])
        for change in (
            {"used_percent": True},
            {"at": "2026-01-01"},
            {"source": "scrape"},
            {"used_percent": -1},
            {"used_percent": 101},
        ):
            with self.assertRaises(ValueError):
                allowance.assess(ROW, BEFORE, {**AFTER, **change})

    def test_failures_cost_and_unequal_samples(self):
        failure = {**ROW, "status": "verification_failed"}
        other = {**failure, "profile": "lite"}
        result = report.compare(
            [ROW, failure, other, {**other, "task_sha256": "other"}], ["baseline", "lite"]
        )
        self.assertTrue(result["unequal_samples"])
        self.assertEqual(result["matched_tasks"], ["t@pin"])
        base = result["profiles"]["baseline"]["matched"]
        self.assertEqual(base["success_rate"], 0.5)
        self.assertEqual(base["failures"], {"verification_failed": 1})
        self.assertEqual(base["tokens"]["input_tokens"]["per_success"], 80)
        self.assertEqual(base["tokens"]["uncached_input_tokens"]["total"], 46)
        self.assertEqual(base["elapsed_seconds"]["per_success"], 240)
        lite = result["profiles"]["lite"]
        self.assertEqual(lite["all"]["attempts"], 2)
        self.assertEqual(lite["matched"]["attempts"], 1)
        self.assertIsNone(lite["matched"]["tokens"]["input_tokens"]["per_success"])
        self.assertIsNone(lite["matched"]["elapsed_seconds"]["per_success"])

    def test_missing_or_incomplete(self):
        self.assertIsNone(report.summary([])["success_rate"])
        for trace in (None, {**ROW["telemetry"], "complete": False}):
            result = report.summary([ROW, {**ROW, "telemetry": trace, "status": "timeout"}])
            usage = result["tokens"]["output_tokens"]
            self.assertEqual(usage["covered_attempts"], 1)
            self.assertIsNone(usage["total"])
            self.assertIsNone(usage["per_success"])
        self.assertFalse(report.compare([ROW], ["baseline", "none"])["matched_tasks"])

    def test_quota_windows_never_pooled(self):
        observations = [
            allowance.assess(ROW, {**BEFORE, "bucket": b}, {**AFTER, "bucket": b})
            for b in ("a", "b")
        ]
        rows = [{**ROW, "allowance": obs} for obs in observations]
        self.assertIsNone(report.summary(rows)["allowance_percentage_points"]["total"])
