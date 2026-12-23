# Standalone Codex vs the full harness

The held-out room-booking project asks Codex to fix availability for
half-open intervals on a booking grid. The same pinned grader checks boundary
cases, seeded schedules and the existing desk adapter. It runs under macOS
isolation and originally rejected the starting implementation.

The standalone path invokes the official Codex CLI directly in a fresh
fixture directory with the common task and scope instructions.
After Codex exits, the evaluation wrapper captures the patch, validates scope
and runs the independent grader. The harness path executes the same task
through the project scheduler, including the automatic debugging workflow,
checkpoint, worker verification and project integration gate. Both paths request
the same CLI model and effort defaults. They use the same authentication and
sandbox flags. The harness explicitly grades the integrated result again.

Round one runs standalone then harness. Round two reverses the order. The
four-attempt cap has no automatic retries. The App Server meter captures the
account reading before each attempt, immediately after and after ten seconds.
Account readings are coarse and include any overlapping activity. The report
excludes allowance deltas when bucket or reset identity cannot be matched.

## Local reproduction

From the repository root, use a new empty directory under `runs/`.

```sh
python3 examples/standalone-comparison/compare.py prepare runs/booking-eval
python3 examples/standalone-comparison/compare.py check runs/booking-eval
python3 examples/standalone-comparison/compare.py run runs/booking-eval
```

The offline path uses pinned reference code and synthetic token events. For a
separately authorized live evaluation with confirmed overages off, use the same
`run` command with `--live --overages-off`. Inspect the resulting `report.json`
for verified outcomes, resource totals, paired allowance readings and saved patches.

## Broader held-out matrix

`broader.py` uses the same runner for three separate projects pinned to harness
1.0.2. Trail profile is a scoped bug fix, recipe scaling adds an exact-arithmetic
feature, and community bulletin repairs an integration. Each project has its
own fixture, grader and public adapter. Both arms start from the same inputs
within a project. Each starts first once, and the second round reverses project
order. The matrix is capped at 12 attempts.

```sh
.venv/bin/python examples/standalone-comparison/broader.py prepare runs/matched-projects
.venv/bin/python examples/standalone-comparison/broader.py check runs/matched-projects
.venv/bin/python examples/standalone-comparison/broader.py run runs/matched-projects
```

The same live authorization and overages flags apply to this separate matrix.
Read the aggregate and per-project results together. The metered readings cover
the account during each attempt, and comparisons require matching reset windows.
