# Project status and validation plan

Agent Harness 1.0.2 is a local tool for running bounded Codex tasks against
pinned synthetic fixtures. It checks the submitted changes with independent
graders and records evidence for comparing workflows.

## Shipped

- A CLI for single tasks, matched experiments, and checkpointed project runs.
- Task guidance selected by category and scope, including a concise workflow
  for single-file fixes.
- Configurable routing, run budgets, cancellation, and guarded live execution.
- Dependency scheduling, patch capture, and scope checks.
- Sandboxed task and integration grading. An integration gate may reuse a fresh
  passing verdict when the staged files, grader, and verification environment match.
- Offline reference and negative controls, plus tools for comparing verified
  outcomes and resource use.

## Verification

The 1.0.2 release passed 45 offline tests on macOS with grading isolation active.
The suite covers fixture and grader integrity, scope checks, checkpoint recovery,
workflow selection, and both verdict reuse and fresh grading. The offline
held-out rehearsals also exercised matched ordering and rejected incorrect
submissions.

Live comparisons use explicit authorization and confirmed paid overages off.
Token counts and account-wide allowance observations are distinct measures.
Reporting lag, coarse counters, and account activity limit attribution.
The available comparisons do not establish general subscription savings.

## Remaining work

- Evaluate on more held-out projects and validate results across environments.
- Improve allowance attribution before making savings claims.
- Keep automatic decomposition, automatic quota polling in the scheduler,
  conflict rebasing, and mid-turn recovery outside the current scope.

See the [usage guide](README.md), [configuration and recovery guide](docs/v1.md),
[held-out workflow protocol](examples/held-out-inventory/README.md), and
[standalone comparison protocol](examples/standalone-comparison/README.md).
