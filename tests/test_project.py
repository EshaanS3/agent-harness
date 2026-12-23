import json
import os
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from harness import (
    config,
    experiments,
    process,
    project,
    project_config,
    providers,
    report,
    runner,
    telemetry,
    verifier,
    workflows,
)
from harness.config import Invalid, digest, read_json, write_json


class Projects(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.manifest = project.demo(self.root / "example")
        self.runs = self.root / "runs"

    def edit(self, update):
        spec = read_json(self.manifest)
        update(spec)
        write_json(self.manifest, spec)
        return project_config.load(self.manifest)

    def test_full_parallel_workflow_verified_and_resume_idempotent(self):
        spec = project_config.load(self.manifest)
        state = project.start(spec, self.runs, mode="parallel")
        directory = Path(state["checkpoint"])
        self.assertEqual(state["status"], "verified", state)
        self.assertEqual(len(state["attempts"]), 3)
        self.assertEqual([r["tier"] for r in state["attempts"]], ["economy", "economy", "balanced"])
        combined = (directory / "integration.patch").read_text()
        for file in ("board.py", "summary.py", "dedup.py"):
            self.assertIn(f"+++ b/{file}", combined)
        board = read_json(directory / "workers" / state["worker_runs"]["board"] / "run.json")
        self.assertNotEqual(board["input_sha256"], board["fixture_sha256"])
        self.assertEqual(project.run(spec, directory), state)

    def matching_integration(self, *, change_grader=False, extra_task=False, change_timeout=False):
        task = config.task_config("python-dedup-001")
        grader = config.grader_bytes(task)
        if change_grader:
            grader += b"\nraise AssertionError('integration-only requirement')\n"
        self.manifest.with_name("integration.py").write_bytes(grader)

        def update(spec):
            spec["tasks"] = spec["tasks"][: 2 if extra_task else 1]
            spec["integration"]["grader"]["sha256"] = digest(grader)
            if change_timeout:
                spec["integration"]["timeout"] = task["verification_timeout_seconds"] + 1

        return self.edit(update)

    def test_identical_integration_reuses_fresh_verdict_only(self):
        spec = self.matching_integration()
        with patch("harness.verifier.verify", wraps=verifier.verify) as grade:
            state = project.start(spec, self.runs)
        folder = Path(state["checkpoint"])
        self.assertEqual(state["status"], "verified")
        self.assertEqual(grade.call_count, 1)
        run_id = state["worker_runs"]["dedup"]
        source = folder / "workers" / run_id
        receipt = read_json(source / "run.json")
        integration = state["integration"]
        self.assertEqual(integration["reused_from"], run_id)
        self.assertEqual(integration["key"], receipt["verification"]["key"])
        self.assertEqual(receipt["workflow"], "scoped-fix")
        self.assertEqual(
            (folder / "integration.patch").read_bytes(), (source / "changes.patch").read_bytes()
        )
        self.assertFalse((folder / "grader.stdout").exists())

        state.update(status="paused", integration=None)
        write_json(folder / "checkpoint.json", state)
        with patch("harness.verifier.verify", wraps=verifier.verify) as grade:
            resumed = project.run(spec, folder)
        self.assertEqual(resumed["status"], "verified")
        self.assertEqual(len(resumed["attempts"]), 1)
        self.assertEqual(grade.call_count, 1)
        self.assertNotIn("reused_from", resumed["integration"])

    def test_integration_rechecks_when_any_verification_input_differs(self):
        variants = (
            ({"extra_task": True}, 3, "verified"),
            ({"change_timeout": True}, 2, "verified"),
            ({"change_grader": True}, 2, "verification_failed"),
        )
        for options, calls, status in variants:
            with self.subTest(options=options):
                spec = self.matching_integration(**options)
                with patch("harness.verifier.verify", wraps=verifier.verify) as grade:
                    state = project.start(spec, self.runs)
                self.assertEqual(grade.call_count, calls)
                self.assertEqual(state["status"], status)
                self.assertNotIn("reused_from", state["integration"])
                self.assertEqual(
                    (Path(state["checkpoint"]) / "integration.patch").exists(), status == "verified"
                )

    def test_verification_key_changes_for_environment_changes(self):
        task = config.task_config("python-dedup-001")
        baseline, grader, _ = config.inputs(task)
        options = {"sandbox": False, "trusted_fake": True, "supervised": True}
        key = verifier.verification_key(task, baseline, grader, **options)
        self.assertIsNotNone(key)
        with patch.dict(verifier.CLEAN, {"LC_ALL": "en_US.UTF-8"}):
            changed = verifier.verification_key(task, baseline, grader, **options)
        self.assertEqual(key["snapshot_sha256"], changed["snapshot_sha256"])
        self.assertEqual(key["grader_sha256"], changed["grader_sha256"])
        self.assertNotEqual(key["environment_sha256"], changed["environment_sha256"])
        self.assertIsNone(
            verifier.verification_key(task, baseline, grader, **{**options, "trusted_fake": False})
        )

    def test_auto_workflow_keeps_full_debugging_for_broader_fixes(self):
        task = config.task_config("python-dedup-001")
        name, prompt = workflows.workflow(task, "auto")
        self.assertEqual(name, "scoped-fix")
        self.assertLess(len(prompt), len(workflows.WORKFLOWS["debugging"]))
        self.assertEqual(workflows.workflow(task, "debugging")[0], "debugging")
        for changes in ({"difficulty": "hard"}, {"allowed_paths": ["a.py", "b.py"]}):
            self.assertEqual(workflows.workflow({**task, **changes}, "auto")[0], "debugging")

    def test_budgets_failures_and_dependencies(self):
        spec = self.edit(lambda s: s["budget"].update(tokens=125))
        state = project.start(spec, self.runs, mode="parallel")
        self.assertEqual(state["status"], "paused")
        self.assertEqual(state["reason"], "observed token budget reached")
        self.assertEqual(len(state["attempts"]), 1)

        def broken(s):
            s["budget"].pop("tokens")
            s["tasks"][0].update(fake_profile="fake-broken")

        spec = self.edit(broken)
        state = project.start(spec, self.runs)
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["jobs"]["dedup"], "verification_failed")
        self.assertEqual(state["jobs"]["board"], "pending")

    def test_cycle_and_manifest_drift(self):
        with self.assertRaisesRegex(Invalid, "cycle"):
            self.edit(lambda s: s["tasks"][0].update(depends_on=["board"]))
        spec = self.edit(lambda s: s["tasks"][0].pop("depends_on"))
        state = project.start(spec, self.runs)
        changed = self.edit(lambda s: s.update(objective="Changed contract"))
        with self.assertRaisesRegex(Invalid, "differs"):
            project.run(changed, Path(state["checkpoint"]))

    def test_conflicts_and_corrupt_delta(self):
        def update(spec):
            spec["tasks"].append({"id": "duplicate", "benchmark": "python-dedup-001"})

        spec = self.edit(update)
        state = project.start(spec, self.runs)
        self.assertEqual(state["status"], "conflict")
        directory = Path(state["checkpoint"])
        self.assertFalse((directory / "integration.patch").exists())
        delta = directory / "workers" / state["worker_runs"]["dedup"] / "delta.json"
        delta.write_text("{}")
        with self.assertRaisesRegex(Invalid, "damaged"):
            project.merge(spec, directory, state, {"dedup"})

    def test_lost_attempt_requires_acknowledgment_and_resumes(self):
        spec = project_config.load(self.manifest)
        with patch("harness.project.schedule", side_effect=KeyboardInterrupt):
            state = project.start(spec, self.runs)
        self.assertEqual(state["status"], "cancelled")
        folder = Path(state["checkpoint"])
        state["status"] = "running"
        state["jobs"]["dedup"] = "running"
        state["attempts"].append(
            {
                "task": "dedup",
                "id": "a" * 32,
                "status": "running",
                "profile": "fake",
                "tier": "economy",
                "tokens": None,
            }
        )
        write_json(folder / "checkpoint.json", state)
        with self.assertRaisesRegex(Invalid, "unclean shutdown"):
            project.run(spec, folder)
        recovered = project.run(spec, folder, recover=True)
        self.assertEqual(recovered["status"], "verified")
        self.assertEqual(recovered["attempts"][0]["status"], "lost")
        self.assertEqual(len(recovered["attempts"]), 4)

    def test_restore_receipt_written_before_checkpoint_update(self):
        spec = project_config.load(self.manifest)
        state = project.start(spec, self.runs)
        folder = Path(state["checkpoint"])
        state.update(status="running", integration=None)
        name = state["attempts"][0]["task"]
        state["jobs"][name] = "running"
        del state["worker_runs"][name]
        state["attempts"][0]["status"] = "running"
        write_json(folder / "checkpoint.json", state)
        recovered = project.run(spec, folder, recover=True)
        self.assertEqual(recovered["status"], "verified")
        self.assertEqual(len(recovered["attempts"]), 3)

    def test_quota_and_route_are_conservative(self):
        spec = self.edit(
            lambda s: s["budget"].update(
                quota={
                    "bucket": "codex",
                    "window": "week",
                    "max_used_percent": 80,
                    "max_age_seconds": 120,
                }
            )
        )
        now = datetime.now(timezone.utc)
        reading = {
            "at": now.isoformat(),
            "reset_at": (now + timedelta(days=2)).isoformat(),
            "bucket": "codex",
            "window": "week",
            "used_percent": 30,
            "source": "manual",
            "exclusive": True,
        }
        state = {"attempts": [], "live": True, "last_quota_at": None}
        deadline = time.monotonic() + 10
        self.assertIsNone(project.admission(spec, state, deadline, reading))
        self.assertIn(
            "threshold", project.admission(spec, state, deadline, {**reading, "used_percent": 80})
        )
        state["last_quota_at"] = reading["at"]
        self.assertIn("reused", project.admission(spec, state, deadline, reading))
        self.assertEqual(project.route(spec, state, "dedup"), ("economy", "economy"))
        attempt = {"task": "dedup", "profile": "economy", "status": "verification_failed"}
        state["attempts"] = [attempt]
        self.assertEqual(project.route(spec, state, "dedup"), ("balanced", "balanced"))
        self.assertFalse(project.may_retry(spec, state, attempt))

    def test_git_input_uses_commit_and_explicit_paths(self):
        repo = self.root / "git-project"
        repo.mkdir()
        code = repo / "module.py"
        code.write_text("value = 1\n")
        (repo / "other.txt").write_text("excluded")
        env = {"PATH": os.defpath, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

        def git(*args):
            return subprocess.check_output(
                ["git", *args], cwd=repo, env=env, timeout=10, stderr=subprocess.PIPE
            )

        git("init", "-q", "--template=")
        git("add", "module.py", "other.txt")
        git(
            "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base"
        )
        commit = git("rev-parse", "HEAD").decode().strip()
        code.write_text("value = 999\n")
        source = {"revision": commit, "paths": ["module.py"]}
        self.assertEqual(project_config.read_source(repo, source), {"module.py": b"value = 1\n"})
        grade = b"from module import value\nassert value == 3\n"
        answer = b"value = 3\n"
        (repo / "grader.py").write_bytes(grade)
        (repo / "answer.py").write_bytes(answer)
        contract = {"path": "grader.py", "sha256": digest(grade)}
        write_json(
            repo / "project.json",
            {
                "objective": "Set value to three",
                "source": source,
                "tasks": [
                    {
                        "id": "value",
                        "task": {
                            "prompt": "Set value to three",
                            "allowed_paths": ["module.py"],
                            "grader": contract,
                            "answer": {"path": "answer.py", "sha256": digest(answer)},
                        },
                    }
                ],
                "integration": {"criteria": "Value is three", "grader": contract},
            },
        )
        spec = project_config.load(repo / "project.json")
        state = project.start(spec, self.runs)
        expected = "verified" if runner.verifier.sandbox_available() else "failed"
        self.assertEqual(state["status"], expected, state)
        self.assertEqual(code.read_text(), "value = 999\n")

    def test_project_cancellation_terminates_worker(self):
        command = [
            *providers.PYTHON,
            "-c",
            "import time; print('worker', flush=True); time.sleep(20)",
        ]
        out = self.root / "output"
        proc = process.execute(
            command,
            self.root,
            providers.CLEAN,
            b"",
            5,
            out,
            self.root / "errors",
            stop=lambda: "cancelled" if out.stat().st_size else None,
        )
        self.assertEqual(proc["reason"], "cancelled")
        self.assertEqual(out.read_text(), "worker\n")
        proc = process.execute(
            command,
            self.root,
            providers.CLEAN,
            b"",
            5,
            out,
            self.root / "errors",
            idle=0.3,
            stop=lambda: None,
        )
        self.assertEqual(proc["reason"], "idle_timeout")

    def test_trace_diagnostic_does_not_store_commands(self):
        path = self.root / "events"
        events = [{"type": "turn.started"}]
        for i in range(2):
            events.append(
                {
                    "type": "item.completed",
                    "item": {"type": "command_execution", "id": str(i), "command": "synthetic"},
                }
            )
        events.append({"type": "turn.failed", "error": {"message": "usage limit reached"}})
        path.write_text("\n".join(json.dumps(e) for e in events))
        row = telemetry.parse(path)
        self.assertTrue(row["quota_limited"])
        self.assertEqual(row["repeated_commands"], 1)
        self.assertNotIn("synthetic", json.dumps(row))

    def test_matched_experiments_and_held_out_review(self):
        variants = ["base=fake:vanilla", "candidate=fake:auto"]
        first = experiments.bench(self.runs, ["python-dedup-001"], variants, 1)
        second = experiments.bench(self.runs, ["python-summary-001"], variants, 1)
        self.assertEqual(first["scheduled"], first["recorded"])
        self.assertEqual(first["comparison"]["profiles"]["candidate"]["all"]["verified"], 1)
        result = experiments.evaluate(
            Path(first["checkpoint"]), Path(second["checkpoint"]), "base", "candidate"
        )
        self.assertEqual(result["input_plus_output_per_verified"], [125.0, 125.0])
        self.assertFalse(result["eligible_for_review"])
        history = report.history(self.runs)["configurations"]
        self.assertEqual(sum(group["resources"]["attempts"] for group in history), 4)
        self.assertEqual(
            {group["workflow"] for group in history}, {"vanilla", "scoped-fix", "implementation"}
        )
        with self.assertRaisesRegex(Invalid, "disjoint"):
            experiments.evaluate(
                Path(first["checkpoint"]), Path(first["checkpoint"]), "base", "candidate"
            )

    def test_routing_policy_variant_and_live_consent(self):
        profiles = dict.fromkeys(
            ("economy", "balanced", "intensive"), {"provider": "fake", "scenario": "reference"}
        )
        profiles["intensive"] = {"provider": "fake", "scenario": "unchanged"}
        policies = {"routing-policy": {"profiles": profiles, "routing": {"bug_fix": "intensive"}}}
        result = experiments.bench(
            self.runs,
            ["python-dedup-001"],
            ["base=fake", "routed=routing-policy:auto"],
            1,
            policies=policies,
        )
        self.assertEqual(result["comparison"]["profiles"]["routed"]["matched"]["verified"], 0)
        self.assertEqual(result["comparison"]["profiles"]["base"]["matched"]["verified"], 1)
        with patch("harness.runner.attempt") as attempt:
            with self.assertRaisesRegex(Invalid, "requires --live"):
                experiments.bench(
                    self.runs, ["python-dedup-001"], ["baseline", "economy"], 1, live=True
                )
            with self.assertRaisesRegex(Invalid, "attempt budget"):
                experiments.bench(
                    self.runs,
                    ["python-dedup-001"],
                    ["baseline", "economy"],
                    1,
                    live=True,
                    overages_off=True,
                    attempt_budget=1,
                )
            attempt.assert_not_called()
