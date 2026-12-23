# Codex CLI and token accounting

**Decision.** Use the official CLI as a subprocess. Keep local benchmark data
inside the Python package so a wheel runs without the checkout. Use manual
subscription snapshots until a documented integration warrants another interface.

## Compatibility evidence

The installed `codex-cli 0.179.0-alpha.5.1` exposed `exec --json`, stdin via
`-`, workspace-write, global approval policy, ephemeral sessions, subagent
controls, ignoring user config/rules and skipping the Git check for temporary
copies. `codex --help`, `codex exec --help` and help-only invocations with the
resolved argument lists passed. `codex login status` returned success with
the exact ChatGPT login indicator. The local CLI emitted a warning about
creating PATH aliases inside the nested sandbox. No raw status output is stored.

The [CLI reference](https://developers.openai.com/codex/cli/reference/) describes
the approval policy and login-status command. The [noninteractive guide](https://developers.openai.com/codex/noninteractive/)
describes automation, configuration isolation and the event stream.
The [configuration reference](https://developers.openai.com/codex/config-reference/)
documents forced login method, provider, workspace restrictions and reasoning
effort. This alpha labels `-c` deprecated. The adapter uses it for settings
without dedicated switches. Recheck on upgrade. Successful help parsing confirms
argument syntax only. No runtime acceptance, account model availability, paid
overage setting or actual model choice was inferred.

The live adapter runs the following shape inside the fresh directory. Dry-run
prints the exact argument vector. An optional model is passed as `--model` and
an optional effort as `-c model_reasoning_effort='"low"'` for the economy profile.

```sh
codex --ask-for-approval never --no-daemon exec --json --ephemeral --ignore-user-config \
  --ignore-rules --no-subagents --disable multi_agent_v2 --skip-git-repo-check --sandbox workspace-write \
  -c 'model_provider="openai"' -c 'forced_login_method="chatgpt"' \
  -c sandbox_workspace_write.exclude_slash_tmp=true \
  -c sandbox_workspace_write.exclude_tmpdir_env_var=true \
  -c sandbox_workspace_write.network_access=false -c 'web_search="disabled"' -
```

Use the runner for live operation. The bare command omits the harness checks.
The baseline requests default model and effort with the same restrictions as
economy. User-specific config is excluded. This is a controlled comparison,
not a measurement of the user's ordinary personalized workflow.

## Evidence handling

The upstream [exec event types](https://github.com/openai/codex/blob/main/codex-rs/exec/src/exec_events.rs)
describe usage per turn. The [JSONL processor](https://github.com/openai/codex/blob/main/codex-rs/exec/src/event_processor_with_jsonl_output.rs)
accumulates deltas from thread totals and consumes the turn accumulator at
completion. The [protocol accounting](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/protocol.rs)
separates cache hits from uncached input. These references follow upstream
main. Exact parity with the installed alpha is unverified.

Sum only complete `turn.completed.usage` records, once per started turn.
Ignore other cumulative counters. Never add cached input to input or reasoning
to output. Missing fields in any turn make that aggregate unavailable. Keep
unknown event counts, raw bytes and line-level parser diagnostics. A malformed
line, error, failed turn, missing completion or unexpected second completion
disqualifies the attempt. Partial counters remain in the record for inspection
and are excluded from report coverage. Tool counts use recognized item types
and IDs so start/completion pairs count once. Observed settings are populated
only from explicit event fields. Missing observations stay null.

Token measurements remain proxies. Percentage points require comparable,
exclusive observations. No dollar conversion, automatic overage check,
hard quota limit or allowance savings estimate is implemented.
