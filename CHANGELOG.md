# Changelog

## 0.1.2 — 2027-01-01

Remediation of the v0.1.1 independent retest findings (two High, two Medium), with 5 additional regression tests (suite now 59).

- Core: subprocess completion again waits for output pipe EOF, not just process exit — a launcher whose children inherited its output handles is no longer reported complete before those children finish (regression introduced by the v0.1.1 temp-file capture). Output is drained on daemon threads into capped buffers, so memory stays bounded.
- Core: the bytecode cache is redirected into the fresh isolated directory (`PYTHONPYCACHEPREFIX`) in addition to `PYTHONDONTWRITEBYTECODE`, so pre-existing stale `.pyc` files can never be read — executions always reflect current source.
- Core (CTest): discovery JSON gets a dedicated 16 MiB capture cap (`DISCOVERY_CAPTURE_BYTES`) instead of the 256 KiB persisted-log cap, so large native suites no longer fail discovery.
- Core (CTest): artifact provenance now covers every executable reported in the JUnit output, including CTest fixtures that run alongside matched targets.
- Compatibility: the saved Fanfare baseline still re-verifies PASS with zero integrity errors.

## 0.1.1 — 2027-01-01

Remediation of the independent v0.1.0 audit (all four P0 and seven P1 findings), with 26 permanent regression tests (`tests/test_audit_regressions.py`; suite now 54 tests).

- Verify: policy binding enforced — unbound plans cannot be verified against policies with mandatory requirements, and bound plans must match the verification policy hash (P0-01).
- Verify: mandatory tier/tag coverage independently re-validated from the plan's own records, including exclusion entries (P0-01, P0-04).
- Adapt: planner computes policy-mandated requiredness before ordinary tier selection, so `required_tiers`/`required_tags` always force inclusion and `required: true` (P0-04).
- Core (CTest): JUnit `status="disabled"`/`notrun` cases are counted as disabled, never passed; discovered targets are reconciled against executed cases; a required test with disabled or missing targets cannot report PASS (P0-02, P1-04).
- Verify: result evidence validated for internal consistency — PASS requires exit 0 with executed and passed cases; raw KNOWN_FAIL is rejected (derived only during policy evaluation); unsupported FAIL/CRASH/TIMEOUT evidence is flagged (P0-03).
- Verify: release eligibility now requires established git provenance and a known candidate SHA; clean-tree/release policies fail closed without git provenance (P1-01).
- Verify: known-failure rules with `baseline_sha` only apply to matching plan baselines (P1-05).
- Core: artifact digest hashes the exact executables recorded by adapter discovery instead of hardcoded build-tree filenames (P1-02).
- Core: CTest discovery shares the test's time budget instead of an independent 30-second timeout (P1-03).
- Core: subprocess output streams to temporary files with a hard capture cap, bounding runner memory (P1-06).
- Verify: JUnit reports add an explicit `gate.integrity` error case whenever a non-PASS gate would otherwise render green (P1-07).
- Core: isolated runner sets `PYTHONDONTWRITEBYTECODE=1` so executions always reflect current source (same-size rewrites within the pyc mtime granularity previously caused intermittent stale-bytecode results).
- Compatibility: plans and results recorded by v0.1.0 still re-verify (excluded-entry `tags` are omitted from the hash payload when empty); the saved Fanfare baseline re-verified PASS with zero integrity errors.

## 0.1.0 — 2027-01-01

- Milestone 0: charter, architecture decisions, and initial Fanfare traceability ledger (`docs/milestones/milestone-0-charter.md`).
- Core: strict v1 manifest/policy/plan validation and JSON Schemas (`schemas/`), `command` and `ctest` adapters, isolated subprocess runner with bounded process-tree termination, log capping, and secret redaction.
- Adapt: deterministic static tier planner (`smoke`, `pr`, `nightly`, `release`, `all`) and `explain`.
- Verify: fail-closed evaluator enforcing integrity hashes, zero-test guard, active/expired `known_failures`, clean-tree/release eligibility checks, and JSON/JUnit/Markdown report output.
- CLI: `doctor`, `discover`, `baseline`, `plan`, `run`, `verify`, `check`, `explain`.
- Added `examples/minimal`, `unittest` selftest suite, documentation, and cross-platform CI workflow.
