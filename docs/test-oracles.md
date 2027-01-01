# Test Oracles and Gate Precedence

TestTube evaluates outcomes from structured native reports and exit codes, never from prose guesses or AI confidence.

## Test Statuses

- `PASS`: executed with at least one case, zero failures, and exit code `0`. Evidence inconsistent with this (zero executed cases, nonzero exit code, failed cases present) is rejected as an integrity error.
- `FAIL`: contract assertion failure or nonzero exit code.
- `CRASH`: fatal signal or Windows NTSTATUS crash exit code.
- `TIMEOUT`: exceeded test or remaining global budget (CTest discovery shares this budget); child process tree terminated. If a detached grandchild holds an output pipe open after the root process exited, the run is still marked `TIMEOUT` but that grandchild may survive (see the known limitation in [security-model.md](security-model.md)).
- `FLAKY`: reserved for mixed multi-attempt outcomes (v0.4).
- `KNOWN_FAIL`: `FAIL` matched by a non-expired `policy.known_failures` rule whose optional `baseline_sha` pin matches the plan baseline. Original `raw_status: "FAIL"` is preserved. A raw `KNOWN_FAIL` supplied as result evidence is rejected.
- `ERROR`: infrastructure, runner, discovery, malformed JUnit, zero-executed-cases, or partial-execution failure.
- `SKIPPED`: required capability absent, or matched CTest targets reported disabled/not-run.
- `NOT_RUN`: skipped due to abort or exhausted global budget.

## Gate Aggregation Precedence

1. Any required test in `{FAIL, CRASH, TIMEOUT, FLAKY}` -> `FAIL`, `release_eligible = false`.
2. Any integrity error (hash mismatch, policy binding violation, mandatory-coverage violation, inconsistent evidence, duplicate ID, missing required result, zero required tests, snapshot mutation, dirty tree violating clean-tree policy, missing Git provenance or missing evidence that Git status succeeded before and after execution under a clean-tree or release policy) or any required test in `{ERROR, NOT_RUN, SKIPPED}` -> `INCONCLUSIVE`, `release_eligible = false`.
3. Any required `KNOWN_FAIL`:
   - If `policy.allow_known_failures` is `true` and `policy.require_release_eligible` is `false` -> `DEV_EXCEPTION`, `release_eligible = false`.
   - Otherwise -> `FAIL`, `release_eligible = false`.
4. Otherwise the gate is `PASS`. Release eligibility requires a clean, unchanged tree, established Git provenance, a known candidate SHA, and successful Git status checks before and after execution.

The JUnit report always reflects the gate: a non-`PASS` gate with no failing test case adds an explicit `gate.integrity` error case so CI consumers cannot read an inconclusive gate as green.
