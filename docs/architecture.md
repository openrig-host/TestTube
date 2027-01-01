# TestTube Architecture

TestTube is structured around strict dependency boundaries between three packages under `src/testtube/`:

1. `testtube.core`:
   - `environment.py`: captures git SHA, branch, dirty status, diff hash, platform, tool versions, and capabilities.
   - `discovery.py`: validates adapter discovery across manifest tests and fails loudly on zero selected tests or missing required selectors.
   - `adapters/base.py`: isolated subprocess execution with dedicated temp dirs and process-tree termination on timeout.
   - `adapters/command.py`: executes explicit argv lists (`shell=False`).
   - `adapters/ctest.py`: uses `ctest --show-only=json-v1` for discovery and `ctest --output-junit` for execution verification.
   - `artifacts.py`: capped redacted logs, artifact digests, and JSON persistence.
   - `runner.py`: validates frozen plan hashes and executes selected tests deterministically in plan order.
2. `testtube.adapt`:
   - `planner.py`: deterministic tier ordering and change-aware selection, explicit selection/exclusion rationale, hashed `RunPlan` (including optional `impact_summary`), and `explain_test`.
   - `git_diff.py`: resolves base/head refs to commit SHAs, records the comparison method, parses `git diff --name-status -M` for added/modified/deleted/renamed/copied paths, and includes dirty/untracked working-tree entries from `git status --porcelain --untracked-files=all`. Fails closed with an explicit error when git is unavailable, the project is not a repository, refs cannot be resolved, or a command fails.
   - `impact.py`: maps changed paths to manifest tests by exact file or directory prefix (normalized POSIX slashes), computes matched paths per test and affected contracts, reports coverage gaps (contracts with zero enabled tests), retains mandatory scope (`required_tiers`, `required_tags`, `smoke`, `critical`), and triggers conservative full-suite fallback with an explicit `fallback_reason` for manifest/policy changes, global build/config changes, unmapped changed files, deleted/disabled tests, or unavailable git history.
   - `proposals.py`: deterministic, stdlib-only advisory proposal generator. It inspects `coverage_gaps`, unmapped changed files, and manifest contracts/tests to emit structured proposals (`suggested_test_id`, `target_paths`, `rationale`, `confidence`, `advisory_only: true`). Proposals are strictly non-authoritative: they never auto-enable tests, never mutate manifests or policies, and never affect planner selection, plan hashes, or verification gate verdicts.
3. `testtube.verify`:
   - `policy.py`: policy helpers and ISO-date expiration checks for `known_failures`.
   - `evaluator.py`: pure fail-closed gate evaluator producing `VerificationReceipt`.
   - `report.py`: writers for `receipt.json`, `junit.xml`, and `report.md`.

Data validation and canonical SHA-256 hashing live in `contracts.py`; shared enums, exit codes, and redaction regexes live in `constants.py`; frozen dataclasses live in `models.py`.

Change-aware planning is opt-in: supplying `--base` or `--head` (or calling `build_plan()` with `base`/`head` and `project_root`) runs `git_diff` and `impact`. Omitting both preserves the v0.1 static tier planner and its plan shape. New optional plan fields (`impact_summary`, per-test `matched_changed_files`, exclusion `exclusion_reason`) are omitted from the canonical hash payload when empty/default, so existing v0.1 plan hashes and manifests still validate. `VerificationReceipt` carries the plan's `impact_summary` into `receipt.json` and renders it in `report.md`.

Advisory proposals are produced by `adapt/proposals.py` and exposed through `testtube propose`, the optional `--propose` flag on `plan`/`explain`, and an advisory section in `report.md`. `plan --propose` may attach a `proposals` object to the plan file for human review, but that key is outside `payload_without_hash()` so the plan hash, selection, and gate verdicts are unchanged. `schemas/proposals.schema.json` documents the versioned proposals payload (`schema_version: 1`).
