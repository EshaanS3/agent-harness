# Repository rules

- Stay within the authorized milestone in SPEC.md. Keep the runner standard-library only.
- Run `python3 -m unittest discover -s tests -v` with local fakes. Never start live
  inference without separate explicit authorization and confirmation that overages are off.
- Keep benchmarks synthetic, pinned and independent of the grader. Review fixture and
  grader changes before updating their hashes.
- Never commit traces, credentials or run directories. Preserve user edits.
