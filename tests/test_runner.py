import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, config, process, providers, runner, verifier, workspace

TASK = "python-dedup-001"
CHECKS = {
    "codex_path": "/fake/codex",
    "environment_clear": True,
    "version": "codex-cli test",
    "flags_supported": True,
    "chatgpt_verified": True,
    "sandbox": True,
}


class Runs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runs = self.root / "runs"

    def test_all_reference_solutions_and_unchanged_baselines(self):
        self.assertEqual(len(config.task_ids()), 6)
        for task in config.task_ids():
            with self.subTest(task=task):
                good = runner.run(task, runs=self.runs)
                bad = runner.run(task, "fake-broken", runs=self.runs)
                self.assertEqual(good["status"], "verified", good)
                self.assertEqual(bad["status"], "verification_failed", bad)
                self.assertNotEqual(good["id"], bad["id"])
                self.assertEqual(good["fixture_sha256"], bad["fixture_sha256"])
                self.assertEqual(good["changed_files"], config.task_config(task)["allowed_paths"])
                self.assertEqual(bad["changed_files"], [])
                self.assertEqual(bad["process"]["exit_code"], 0)
                folder = self.runs / good["id"]
                self.assertEqual(json.loads((folder / "run.json").read_text()), good)
                self.assertIn("diff --git", (folder / "changes.patch").read_text())
                self.assertTrue((folder / "events.jsonl").stat().st_size)
                self.assertEqual(good["telemetry"]["source"], "synthetic")
                self.assertEqual((folder / "stderr.log").read_bytes(), b"")
                failure = (self.runs / bad["id"] / "grader.stderr").read_text()
                self.assertTrue(failure)
                if task == "python-priority-001":
                    self.assertIn("missing shared priority key", failure)

    def test_retry_grader_accepts_eager_and_lazy_option_validation(self):
        task = config.task_config("python-retry-001")
        baseline, grader, lazy = config.inputs(task)
        eager = (
            lazy
            + b"""

lazy_schedule = schedule


def schedule(delays, *, start, deadline, cap):
    if any(type(n) is not int or n < 0 for n in (start, deadline, cap)):
        raise ValueError("invalid window")
    return lazy_schedule(delays, start=start, deadline=deadline, cap=cap)
"""
        )
        missing_validation = lazy.replace(
            b'        raise ValueError("invalid window")', b"        return"
        )
        cases = (
            ("lazy", lazy, "verified"),
            ("eager", eager, "verified"),
            ("missing", missing_validation, "verification_failed"),
        )
        for name, solution, expected in cases:
            with self.subTest(name=name):
                output = self.root / name
                output.mkdir()
                verdict = verifier.verify(
                    task, {**baseline, "retry.py": solution}, grader, output, trusted_fake=True
                )
                self.assertEqual(verdict["status"], expected)

    def test_grader_integrity_and_untrusted_verification(self):
        task = config.task_config(TASK)
        baseline, grader, _ = config.inputs(task)
        with patch("harness.verifier.execute") as launch:
            changed = verifier.verify(task, baseline, grader + b"#", self.root, trusted_fake=True)
            blocked = verifier.verify(task, baseline, grader, self.root)
            self.assertEqual(changed["status"], "verification_unavailable")
            self.assertIn("integrity", changed["detail"])
            self.assertEqual(blocked["status"], "verification_unavailable")
            launch.assert_not_called()
        with patch("harness.verifier.execute", return_value={"reason": "timeout"}):
            result = verifier.verify(task, baseline, grader, self.root, trusted_fake=True)
            self.assertEqual(result["status"], "timeout")

    def test_new_deleted_binary_and_executable(self):
        root = self.root / "work"
        baseline = {"a": b"A", "b": b"B", "c": b"C"}
        workspace.materialize(root, baseline)
        (root / "b").unlink()
        (root / "a").chmod(0o755)
        (root / "c").write_bytes(b"")
        (root / "new").write_bytes(b"\x00binary")
        output = self.root / "diff"
        _, changed, bad = workspace.inspect(root, baseline, ["a", "c"], output)
        self.assertEqual(changed, ["a", "b", "c", "new"])
        self.assertEqual(bad, ["b", "new"])
        for marker in ("deleted file mode", "GIT binary patch", "new mode 100755"):
            self.assertIn(marker, output.read_text())

    def test_patch_for_file_directory_transition(self):
        patch_bytes = workspace.diff({"nested/old": b"old\n"}, {"nested": b"new\n"}, set())
        self.assertIn(b"+++ b/nested\n", patch_bytes)
        self.assertIn(b"--- a/nested/old\n", patch_bytes)

    def test_symlink_hardlink_and_git_tricks(self):
        work = self.root / "work"
        work.mkdir()
        outside = self.root / "secret"
        outside.write_text("DO NOT READ")
        (work / "link").symlink_to(self.root)
        os.link(outside, work / "hard")
        (work / ".Git").mkdir()
        (work / ".gitignore").write_text("*")
        files, _, violations = workspace.capture(work)
        self.assertFalse(files)
        self.assertCountEqual(violations, [".Git", "link", "hard", ".gitignore"])
        self.assertEqual(outside.read_text(), "DO NOT READ")
        self.runs.symlink_to(work)
        with self.assertRaises(config.Invalid):
            runner.run(TASK, runs=self.runs)

    def test_invalid_config(self):
        for name in ("../dedup", "unknown", "/tmp/override"):
            with self.assertRaises(config.Invalid):
                config.task_config(name)
        task = config.task_config(TASK)
        for bad in (
            {"execution_timeout_seconds": False},
            {"allowed_paths": ["../x"]},
            {"verification_timeout_seconds": 0},
            {"allowed_paths": ["/tmp/x"]},
            {"allowed_paths": ["x/../y"]},
            {"command": "anything"},
        ):
            with patch("harness.config.read_json", return_value={**task, **bad}):
                with self.assertRaises(config.Invalid):
                    config.task_config(TASK)
        with self.assertRaises(config.Invalid):
            config.inputs({**task, "fixture_sha256": "a" * 64})
        with self.assertRaises(config.Invalid):
            config.inputs({**task, "grader_sha256": "a" * 64})

    def simulated(self, code):
        command = [*providers.PYTHON, "-c", code]
        task = {**config.task_config(TASK), "execution_timeout_seconds": 1}
        with (
            patch("harness.runner.task_config", return_value=task),
            patch("harness.providers.invocation", return_value=(command, b"", providers.CLEAN)),
        ):
            return runner.run(TASK, runs=self.runs)

    def test_scope_and_trace_gate_grading(self):
        valid = """print('{"type":"turn.started"}')
print('{"type":"turn.completed"}')
"""
        with patch("harness.verifier.verify") as grade:
            row = self.simulated(valid + 'open("outside", "w").close()')
            self.assertEqual(row["status"], "scope_violation")
            self.assertEqual(row["scope_violations"], ["outside"])
            for failure in ('print("{")', "raise SystemExit(3)", 'print(\'{"type":"error"}\')'):
                row = self.simulated(valid + failure)
                self.assertEqual(row["status"], "execution_failed")
            grade.assert_not_called()

    def test_provider_timeout_partial_evidence_and_tree(self):
        marker = self.root / "leaked"
        child = f"import time;time.sleep(1.4);open({str(marker)!r},'w').close()"
        code = f"""import subprocess, sys, time
print('{{"type":"turn.started"}}', flush=True)
print('partial stderr', file=sys.stderr)
open('dedup.py','w').write('partial')
subprocess.Popen([sys.executable,'-I','-c',{child!r}])
time.sleep(30)
"""
        row = self.simulated(code)
        self.assertEqual(row["status"], "timeout")
        self.assertEqual(row["changed_files"], ["dedup.py"])
        self.assertEqual(row["verification"]["status"], "not_run")
        self.assertIsNotNone(row["process"]["exit_code"])
        folder = self.runs / row["id"]
        self.assertIn("turn.started", (folder / "events.jsonl").read_text())
        self.assertIn("partial stderr", (folder / "stderr.log").read_text())
        self.assertTrue(row["telemetry"]["errors"])
        time.sleep(0.65)
        self.assertFalse(marker.exists())

    def test_interruption_and_missing_binary(self):
        def invoke(cmd):
            return process.execute(
                cmd, self.root, providers.CLEAN, b"", 2, self.root / "out", self.root / "err"
            )

        with patch.object(subprocess.Popen, "communicate", side_effect=KeyboardInterrupt):
            proc = invoke([*providers.PYTHON, "-c", "import time;time.sleep(5)"])
            self.assertEqual(proc["reason"], "interrupted")
            self.assertIsNotNone(proc["exit_code"])
        self.assertEqual(invoke(["/nonexistent/cmd"])["reason"], "launch_error")

    def test_os_restrictions_when_available(self):
        if not verifier.sandbox_available():
            self.skipTest("macOS sandbox not available here")
        work = self.root / "restricted"
        work.mkdir()
        outside = self.root / "outside"
        outside.write_text("inaccessible")
        code = (
            verifier.PROBE
            + """
try:
    pathlib.Path("../outside").read_text()
except PermissionError:
    pass
else:
    raise SystemExit(2)
"""
        )
        proc = subprocess.run(
            verifier.restricted(work) + ["-c", code],
            cwd=work,
            capture_output=True,
            env=providers.CLEAN,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class LiveGuards(unittest.TestCase):
    def test_macos_bundled_cli_without_path(self):
        outputs = [
            subprocess.CompletedProcess([], 0, out, b"")
            for out in (b"codex-cli test", b"Usage: codex exec", b"Logged in using ChatGPT")
        ]
        with (
            patch("sys.platform", "darwin"),
            patch(
                "shutil.which",
                side_effect=lambda name, **kwargs: {
                    "git": "/usr/bin/git",
                    providers.MACOS_CODEX: providers.MACOS_CODEX,
                }.get(name),
            ),
            patch("harness.verifier.sandbox_available", return_value=True),
            patch("subprocess.run", side_effect=outputs) as probe,
            patch("harness.runner.execute") as execute,
        ):
            preview = runner.run(TASK, "baseline", dry_run=True)
        self.assertEqual(preview["checks"]["codex_path"], providers.MACOS_CODEX)
        self.assertTrue(preview["checks"]["chatgpt_verified"])
        self.assertTrue(preview["checks"]["flags_supported"])
        self.assertEqual(preview["command"][0], providers.MACOS_CODEX)
        self.assertEqual(
            [call.args[0][0] for call in probe.call_args_list], [providers.MACOS_CODEX] * 3
        )
        execute.assert_not_called()

    def test_path_precedence_and_missing_cli(self):
        with (
            patch("sys.platform", "darwin"),
            patch("shutil.which", return_value="/bin/codex") as which,
        ):
            self.assertEqual(providers.find_codex(), "/bin/codex")
            which.assert_called_once_with("codex")
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("shutil.which", return_value=None),
            patch("subprocess.run") as probe,
        ):
            checks = providers.preflight({})
            self.assertIsNone(checks["codex_path"])
            self.assertFalse(checks["chatgpt_verified"])
            probe.assert_not_called()
            with self.assertRaisesRegex(config.Invalid, "CLI not found"):
                providers.authorize({"provider": "codex"}, True, True, checks)

    def test_no_abbreviated_consent(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.parser().parse_args(["run", TASK, "--profile", "baseline", "--li", "--over"])

    def test_default_dry_run_and_live_gates(self):
        with (
            patch("harness.runner.checks", return_value=CHECKS),
            patch("harness.runner.execute") as execute,
        ):
            preview = runner.run(TASK, "economy", dry_run=True)
            self.assertIn('model_reasoning_effort="low"', preview["command"])
            for name, options in [
                ("baseline", {}),
                ("baseline", {"live": True}),
                ("fake", {"live": True}),
                ("fake", {"overages_off": True}),
            ]:
                with self.assertRaises(config.Invalid):
                    runner.run(TASK, name, **options)
            execute.assert_not_called()
        for key in CHECKS:
            with self.assertRaises(config.Invalid):
                providers.authorize({"provider": "codex"}, True, True, {**CHECKS, key: False})
        providers.authorize({"provider": "codex"}, True, True, CHECKS)

    def test_guarded_command(self):
        cmd = providers.codex_command({"model": "test-model"})
        self.assertEqual(cmd[:5], ["codex", "--ask-for-approval", "never", "--no-daemon", "exec"])
        for word in (
            "--json",
            "--no-subagents",
            "multi_agent_v2",
            "--ephemeral",
            "--ignore-user-config",
            "workspace-write",
            'model_provider="openai"',
            'forced_login_method="chatgpt"',
            "sandbox_workspace_write.network_access=false",
            "test-model",
        ):
            self.assertIn(word, cmd)
        self.assertFalse(any("bypass" in arg or "danger" in arg for arg in cmd))
        self.assertEqual(cmd[-1], "-")

    def test_status_exact_match_and_environment(self):
        for status, ok in [
            (b"Logged in using ChatGPT", True),
            (b"ChatGPT unavailable", False),
            (b"Logged in using an API key", False),
            (b"Logged in using ChatGPT\nAPI key", False),
        ]:
            results = [
                subprocess.CompletedProcess([], 0, out, b"")
                for out in (b"codex-cli test", b"Usage: codex exec", status)
            ]
            with (
                patch.dict(
                    os.environ,
                    {"CODEX_API_KEY": "test", "OTHER_SECRET": "test", "OPENAI_BASE_URL": "test"},
                ),
                patch("shutil.which", return_value="/fake/codex"),
                patch("subprocess.run", side_effect=results) as probe,
            ):
                checks = providers.preflight({})
                self.assertEqual(checks["chatgpt_verified"], ok)
                self.assertFalse(checks["environment_clear"])
                self.assertEqual(probe.call_count, 3)
                for args, kwargs in probe.call_args_list:
                    self.assertIn(args[0][-1], ["--version", "--help", "status"])
                    self.assertFalse(
                        {"CODEX_API_KEY", "OTHER_SECRET", "OPENAI_BASE_URL"} & kwargs["env"].keys()
                    )

    def test_bad_profiles_and_cli_error(self):
        for key, value in (
            ("provider", "api"),
            ("args", "--trust"),
            ("model", "--oss"),
            ("reasoning_effort", "unrecognized"),
            ("sandbox", "unrestricted"),
        ):
            with patch(
                "harness.config.read_json", return_value={"bad": {"provider": "codex", key: value}}
            ):
                with self.assertRaises(config.Invalid):
                    config.profile_config("bad")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["run", TASK, "--profile", "baseline"]), 2)
            self.assertIn("invalid_configuration", err.getvalue())
