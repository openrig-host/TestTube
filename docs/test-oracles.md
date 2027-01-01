# Test Oracles and Gate Precedence

TestTube evaluates outcomes from structured native reports and exit codes, never from prose guesses or AI confidence.

## Test Statuses

- `PASS`: executed with at least one case and zero failures.
- `FAIL`: contract assertion failure or nonzero exit code.
- `CRASH`: fatal signal or Windows NTSTATUS crash exit code.
- `TIMEOUT`: exceeded test or remaining global budget; child process tree terminated.
- `FLAKY`: reserved for mixed multi-attempt outcomes (v0.4).
- `KNOWN_FAIL`: `FAIL` matched by a non-expired `policy.known_failures` rule. Original `raw_status: "FAIL"` is preserved.
- `ERROR`: infrastructure, runner, discovery, malformed JUnit, or zero-executed-cases failure.
- `SKIPPED`: required capability absent.
- `NOT_RUN`: skipped due to abort or exhausted global budget.

## Gate Aggregation Precedence

1. Any required test in `{FAIL, CRASH, TIMEOUT, FLAKY}` -> `FAIL`, `release_eligible = false`.
2. Any integrity error (hash mismatch, duplicate ID, missing required result, zero required tests, snapshot mutation, dirty tree violating clean-tree policy) or any required test in `{ERROR, NOT_RUN, SKIPPED}` -> `INCONCLUSIVE`, `release_eligible = false`.
3. Any required `KNOWN_FAIL`:
   - If `policy.allow_known_failures` is `true` and `policy.require_release_eligible` is `false` -> `DEV_EXCEPTION`, `release_eligible = false`.
   - Otherwise -> `FAIL`, `release_eligible = false`.
4. Otherwise -> `PASS`, `release_eligible = (not tree_dirty and not snapshot_changed)`.
