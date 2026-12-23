# Held-out inventory workflow evaluation

This synthetic inventory project has three tasks covering stock parsing,
allocation and report assembly. The earlier live evaluation used a different
fixture. The report task depends on both upstream tasks. Three task graders and
one project-level integration grader are pinned separately from the starting files.
The provider workspace receives only the starting source and verified prerequisite
changes. Reference solutions are used by the offline fake provider.

| Variant | Prompt treatment | Codex effort |
| --- | --- | --- |
| Vanilla | Project objective and task contract | CLI default |
| Guided | Same objective and contract plus the task-specific harness workflow | CLI default |

Both variants use the same harness scheduler, task graph, safety settings and
verification. The comparison measures the effect of the extra workflow instructions.
Verified upstream implementations can differ, which intentionally affects the
dependent task as part of the project outcome. Each variant starts from a fresh
copy of the same commit. Round one runs vanilla then guided. Round two reverses
that order. The maximum is four projects and 12 live worker attempts, with one
attempt per task and no escalation. Failed prerequisites block dependent tasks.

## Prepare and rehearse offline

From the harness checkout, use a new empty directory under the ignored `runs/`
directory. The evaluator initializes a separate local Git repository inside it.

```sh
python3 examples/held-out-inventory/evaluate.py prepare runs/inventory-evaluation
python3 examples/held-out-inventory/evaluate.py plan runs/inventory-evaluation
python3 examples/held-out-inventory/evaluate.py check-graders runs/inventory-evaluation
python3 examples/held-out-inventory/evaluate.py run runs/inventory-evaluation
```

`plan` verifies the starting Git tree, prompts, graders, references and resolved
workflow text against the frozen configuration. The grader check rejects an
incorrect implementation for each task and integration. The fake end-to-end
run requires macOS verification isolation because this example uses a pinned Git
fixture. Its report demonstrates the comparison workflow with synthetic token data.

## Live protocol

Run only after separate authorization and confirmation that paid overages are off.
Use the prepared directory and a compatible ChatGPT-authenticated Codex CLI.

```sh
python3 examples/held-out-inventory/evaluate.py run runs/inventory-evaluation --live --overages-off
```

The runner reads the account allowance immediately before and after each
complete project and again after ten seconds. It uses the documented
[Codex App Server allowance endpoint](https://developers.openai.com/codex/app-server/#6-rate-limits-chatgpt).
If readings are unavailable or the main meter is exhausted, it stops instead
of starting further projects. No other benchmark attempts are scheduled.

Use `report.json` in the evaluation folder to compare verified projects first,
then resource totals and tokens per verified project. Totals include work on
failed projects. A complete project must pass integration. Read allowance
deltas as percentage-point movement in each account bucket and window.
Reset crossings, missing windows and counter reversals are excluded from
delta calculations. Account activity, rounded readings and reporting lag
limit per-project attribution. Keep the raw before, immediate after and settled
after readings with the checkpoint. The live path has separate authorization
from the offline rehearsal.
