# Local agent harness

The harness runs individual coding tasks, dependency-aware projects and matched
benchmark experiments. A clean exit, valid trace, in-scope change set and
independent checks are required for verification.
Offline operation needs Python 3.11+ and Git on the system path. The default
provider uses local fixture bytes and fabricated counters. No model is involved.

## Run from this checkout

```sh
python3 -m harness list
python3 -m harness run python-dedup-001
python3 -m harness run python-dedup-001 --profile fake-broken
python3 -m harness compare fake fake-broken
python3 -W error -m unittest discover -v
```

The third command deliberately returns 1. Expect one verified fix and one rejected
unchanged copy per pair. Run each command separately if your shell exits on error.
Tests use temporary run directories and mocked Codex probes.

For an installed `harness` command, the following offline build uses existing pip
(22.3+) and setuptools (70.1+) in the build interpreter. The target virtual
environment needs no build tools or runtime dependencies. Run from the project root.

```sh
python3 -m venv --without-pip .venv
python3 -m pip wheel --no-index --no-deps --no-build-isolation -w dist .
python3 -m pip --python .venv install --no-index --force-reinstall dist/local_agent_harness-1.0.2-py3-none-any.whl
.venv/bin/harness list
```

The wheel includes its own benchmark data. Rebuild after editing the checkout,
or use `python3 -m harness` directly. Run from a trusted folder. Evidence goes in
`./runs/` under the current directory.

## Run a complete offline project

```sh
harness init runs/example
harness project runs/example/project.json --mode parallel > runs/example-result.json
project_checkpoint=$(python3 -c 'import json; print(json.load(open("runs/example-result.json"))["checkpoint"])')
harness checkpoint "$project_checkpoint"
harness usage "$project_checkpoint"
harness resume runs/example/project.json "$project_checkpoint"
```

Use a fresh example directory for each initialization. The example runs dedup and
summary in isolation, then provides both verified changes to the board task.
Three independent worker graders and the integrated regression must pass before
the checkpoint contains an `integration.patch`. Use `harness cancel CHECKPOINT`
from another terminal to stop admission and end active workers. Send Ctrl-C to
the running command for the same effect. A completed checkpoint resumes without
running its workers again.

The default mode is single-agent. Parallel mode is an explicit project choice.
The scheduler owns priorities, dependencies, attempt reservation and integration.
Each Codex invocation gets at most one task and a single relevant workflow.
See [project and policy configuration](docs/v1.md) for custom pinned Git sources,
roles, budgets, recovery, matched experiments and held-out evaluation.

## What runs

The [held-out inventory evaluation](examples/held-out-inventory/README.md)
compares the vanilla prompt and task-specific workflows at default effort,
with independent project verification and account allowance readings.

[Tasks](harness/benchmarks/tasks) specify a prompt, exact relative paths, timeouts,
category and SHA-256 pins for the fixture, grader and offline answer. Each starts
from the same seven-file [jobs fixture](harness/benchmarks/fixtures/jobs).
The fixture digest covers a sorted JSON map of file names to content digests.
Only packaged synthetic tasks are supported. Review pins and code together.

| Task | Independent acceptance checks |
| --- | --- |
| `python-dedup-001` | Absolute time across offsets, stable ties, order and copying |
| `python-summary-001` | One-pass group totals, Unicode names, filters and ordering |
| `python-inbox-001` | Malformed lines, strict value types, line numbers and recovery |
| `python-priority-001` | Existing behavior, syntax tree and use of one shared sort key |
| `python-board-001` | Storage adapter, revisions, ties, deletion and reopening |
| `python-retry-001` | Lazy consumption, option validation at call time or on first advance, caps and deadline boundaries |

[Profiles](harness/benchmarks/profiles.json) allow either a fake scenario
(`reference` or `unchanged`) or Codex with optional `model` and
`reasoning_effort`. No arbitrary commands, endpoints or extra flags are accepted.
Execution and grading limits are 300 s and 10 s respectively. No harness retries.

Each workspace is a fresh temporary copy. A separate private Git index computes
a binary patch against the pinned original, including ordinary new files, deletions
and executable-bit changes. Links, special files, Git control paths, oversized
submissions and unsupported names fail scope checks. Unsafe entries are recorded
as violations and excluded from the patch. The original repository is untouched.
Only a clean snapshot is sent for grading. The grader is rechecked against its pin.

## Evidence and comparison

Each private `runs/<id>/` contains `task.json`, `run.json`, raw `events.jsonl`,
`stderr.log`, and, when available, `changes.patch`, `grader.stdout`,
`grader.stderr` and `allowance.json`. Inspect `process.reason`, `telemetry.errors`
and `verification` for failures. The trace may contain sensitive code, prompts
or command output. Keep artifacts private. This checkout ignores `runs/` in Git.
Other directories need their own ignore rules. Temporary workspaces are removed
automatically. To discard evidence, remove only the specific run folder you
reviewed. The harness does no bulk cleanup.

- Exit 0 means successful command or `verified` attempt. Exit 1 covers
  `verification_failed`, `scope_violation`, `execution_failed`, `timeout` and
  `verification_unavailable` during an attempt. Exit 2 indicates rejected arguments,
  `invalid_configuration` or unavailable prerequisites before launch. Preflight
  refusals and dry runs do not enter the denominator.
- `harness compare fake fake-broken --json` includes all attempts and a second
  calculation restricted to identical task IDs **and full task hashes** shared
  by every profile. Unequal repetition counts remain visible. Elapsed time includes
  setup after preflight, provider, capture and grading. Every measured attempt,
  including failures, contributes to totals and per-verified-success figures.
- Coverage is reported per resource. Partial or missing coverage makes its total
  unavailable. Zero verified successes gives an undefined per-success value.
  JSON uses `null`, text uses `n/a`. Cached input is part of input. Uncached input
  is input minus cached. Reasoning is within output. Keep these categories separate.
  Fake counters cannot estimate subscription consumption. No prices or savings
  are inferred. See [accounting and interface evidence](docs/decisions/0001-codex.md).

## Codex preflight and opt-in

These commands use version, help and login-status probes only, plus a local
verification sandbox check. They do not start a model.

```sh
python3 -m harness doctor
python3 -m harness run python-dedup-001 --profile baseline --dry-run
python3 -m harness run python-dedup-001 --profile economy --dry-run
```

`codex_path` shows which executable was checked. The harness looks for `codex`
on PATH first. On macOS, if that lookup fails, it checks the CLI bundled in
`/Applications/ChatGPT.app`. A null path means neither lookup found an executable
and the login check could not run. The same path is used for all checks and
execution. A failed login or incompatible CLI never triggers a switch to a
different installation.

Live use requires the official CLI, an unambiguous ChatGPT login, compatible
flags, no conflicting provider/auth environment overrides, a passing macOS
verification sandbox and **explicit authorization with paid overages verified
off**. The harness has no billing-setting probe. `--overages-off` is the operator's
attestation for one invocation. Never supply it if unsure. Only HOME, PATH and
CODEX_HOME may reach Codex from the parent's environment. API credentials are
excluded. Login and global configuration are never changed by the harness.

Codex receives only the task prompt and scope instructions via stdin inside the
temporary copy. The command requests workspace-write, no approval escalation,
no subagents and no shell network or web search. The Codex service itself
requires connectivity. Use a trusted installation, a clean local account and
synthetic data only. Workspace-write can allow reads outside the work directory.
It does not guarantee secrecy of local files or graders.

Grading uses isolated Python with a minimal environment and a separate
macOS `sandbox-exec` policy. It permits interpreter, system and staged input reads,
denies network access and file writes, and runs a denial probe first.
A temporary directory alone provides no security boundary. If sandboxing fails
or the OS is unsupported, live execution is refused. Only exact pinned fake
answers and unchanged fixtures may be graded without the OS sandbox. In-process
Python tests cannot resist a deliberately adversarial submission. Treat these
results as checks on cooperative synthetic tasks. Timeouts terminate the process
group on POSIX and reap the direct child. Detached descendants can escape a
process group. A timeout sets no hard token or allowance cap.

### Optional manual subscription observations

Record JSON immediately before and after **each** attempt. Use timezone-aware
timestamps, the same quota bucket, window and reset instant, and a used percentage
from 0 to 100. Set `exclusive` to false if other account activity or delayed
measurement makes attribution uncertain. Example of one observation follows.

```json
{
  "at": "2026-01-01T10:00:00Z",
  "used_percent": 25,
  "bucket": "example-bucket",
  "window": "5h",
  "reset_at": "2026-01-01T12:00:00Z",
  "exclusive": true,
  "source": "manual"
}
```

Attach once with `harness snapshot RUN_ID before.json after.json`. Store input files
outside version control. Snapshots must bracket the attempt by at most five minutes
on either side. Changed buckets/windows, resets, counter reversals, overlap with
other recorded Codex attempts, uncertain activity, fake runs or ambiguous timing
produce no attributable delta. Different windows are never pooled. The runner
cannot detect unrelated external activity or correct for rounding and reporting lag.
Automatic app-server quota telemetry is deferred.

### First live trial, pending separate authorization

Check that the current default model advertises low effort and that the preflight
passes. After authorization and billing verification only, run the following
commands individually, taking independent manual snapshots if available.

```sh
harness run python-dedup-001 --profile baseline --live --overages-off
harness run python-dedup-001 --profile economy --live --overages-off
harness compare baseline economy
```

Use a fresh results directory for the pair. Both profiles use the CLI default
model under identical safety controls. Only the second requests low reasoning
effort. Check the observed settings where exposed. Two attempts can reveal
plumbing or quality problems but cannot establish general efficiency gains.
