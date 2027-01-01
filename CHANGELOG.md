# Changelog

## 0.3.0 — 2027-01-01

Milestone 3 (`v0.3` — Advisory Coverage Proposals), with 11 new tests (`tests/test_proposals.py`; suite now 88 tests).

- Adapt: new `adapt/proposals.py` (Python standard library only, zero network/API dependencies) inspects `coverage_gaps`, unmapped changed files, and manifest contracts/tests to emit deterministic, structured advisory proposals with `suggested_test_id`, `target_paths`, `contracts`, `rationale`, `confidence`, and `advisory_only: true`. Includes manifest-only coverage-gap detection and `proposals_from_plan()`.
- Non-authoritative by construction: proposals never auto-enable tests, never mutate manifests or policies, and never alter planner selection, deterministic plan hashes, or v0.1/v0.2 gate verdicts.
- CLI: new `testtube propose` command (manifest-only, `--base`/`--head`, or frozen `--plan` input, optional `--out`); optional `--propose` flag on `plan` and `explain` (`--proposals-out` and optional `explain --manifest`). `plan --propose` attaches advisory proposals outside the canonical hash payload so plan hashes remain unchanged.
- Reports/schema: `report.md` renders an "Advisory Proposals (Non-Authoritative)" section; added versioned `schemas/proposals.schema.json` (`schema_version: 1`) and optional `proposals` property to `plan.schema.json`.
- Docs/tests: updated `README.md`, `docs/architecture.md`, `docs/configuration.md`, `CHANGELOG.md`; added 11 unit/CLI/report tests in `tests/test_proposals.py`; version bumped to `0.3.0`.
- Compatibility: all 77 prior tests pass unchanged.

## 0.2.0 — 2027-01-01

Milestone 2 (`v0.2` Adapt — change-aware test selection), with 16 new tests (`tests/test_adapt_impact.py`; suite now 77 tests).

- Adapt: new `adapt/git_diff.py` resolves `--base`/`--head` refs to commit SHAs (defaulting to `HEAD`), records the comparison method, parses `git diff --name-status -M` for added, modified, deleted, copied, and renamed paths (renames carry both old and new paths), and explicitly includes dirty and untracked working-tree files from `git status --porcelain --untracked-files=all`. Unavailable git history, unresolvable refs, or failed commands fail closed with an explicit error.
- Adapt: new `adapt/impact.py` maps changed paths to manifest tests and contracts by exact file or directory prefix (normalized POSIX slashes), retains mandatory scope (`required_tiers`, `required_tags`, `smoke`, `critical` tags), reports coverage gaps for contracts with zero enabled tests, and triggers conservative full-suite fallback with a recorded `fallback_reason` for manifest/policy changes, global build/config file changes (configurable `fallback_globs`/`fallback_prefixes` with sensible defaults), unmapped changed files, deleted or disabled tests, and unavailable git history.
- Planner/CLI: `build_plan()` accepts `project_root`, `base`, `head`, manifest/policy paths, and precomputed diff/impact; `plan` and `check` wire `--base`/`--head` into change-aware selection, preserve deterministic `tier_rank`/`test_id` ordering, and emit explicit per-test `selection_reason`/`exclusion_reason` plus `matched_changed_files`. Omitting `--base`/`--head` preserves the v0.1 static tier planner.
- Explain: `testtube explain` now reports matched changed files, all changed files, plan fallback reason, policy/tag rules, and `selection_reason`/`exclusion_reason`.
- Verify/report: `plan.json`, `receipt.json`, and `report.md` include `impact_summary` (resolved refs/SHAs, comparison method, changed files, fallback reason, coverage gaps, affected contracts).
- Compatibility: new optional fields (`impact_summary`, `matched_changed_files`, `exclusion_reason`, manifest fallback config) are omitted from canonical hash payloads when empty/default, so existing v0.1 plans, manifests, and hashes remain valid; all 61 prior tests pass unchanged.
- Docs/schema: updated `README.md`, `docs/architecture.md`, `docs/configuration.md`, JSON Schemas (`plan`, `manifest`, `receipt`), and bumped version to `0.2.0`.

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
