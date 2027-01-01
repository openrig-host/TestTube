# Configuration Reference (Schema v1)

Formal JSON Schemas live in `schemas/manifest.schema.json`, `schemas/policy.schema.json`, `schemas/plan.schema.json`, `schemas/receipt.schema.json`, and `schemas/proposals.schema.json`.

## Manifest (`testtube.manifest.json`)

- `schema_version`: must be integer `1`.
- `project`: non-empty project identifier.
- `contracts`: non-empty array of `{id, owner, intent, status?, risk?, revision?, notes?}`.
- `tests`: non-empty array of test definitions referencing valid contract IDs:
  - `adapter`: `"command"` or `"ctest"`.
  - `command` (required for `command` adapter): non-empty argv array of strings. `"${PYTHON}"` in `argv[0]` expands to the active Python interpreter (`sys.executable`). Shell wrappers are rejected.
  - `native_selector` (required for `ctest` adapter): regex matched against `ctest --show-only=json-v1` test names.
  - `tier`: e.g. `smoke`, `pr`, `nightly`, `release`.
  - `timeout_seconds`: positive number (default `60`).
  - `required`: boolean (default `true`).
  - `enabled`: boolean (default `true`).
  - `required_capabilities`: list of capability strings required before executing the test.
  - `cwd`, `build_dir`, `paths`: project-relative paths with no `..` traversal. Out-of-tree CMake build directories are passed via CLI `--build-dir`. `paths` entries use exact file matching or directory-prefix matching after POSIX slash normalization.
- Change-aware fallback configuration (optional, top level or under `impact`):
  - `fallback_globs`: extra glob patterns whose changes force a conservative full-suite fallback (e.g. `config/*.ini`).
  - `fallback_prefixes`: extra directory prefixes whose changes force full-suite fallback (e.g. `schema/`).
  - Default global fallback patterns include `CMakeLists.txt` (any directory), `CMakePresets.json`, `pyproject.toml`, `setup.py`, `setup.cfg`, `Makefile`, `meson.build`, `build.gradle*`, `Cargo.toml`, and `.github/workflows/*`.

## Change-Aware Planning (`--base` / `--head`)

- Passing `--base` and/or `--head` to `plan` or `check` resolves both refs to commit SHAs (omitted refs default to `HEAD`) and records the resolved SHAs plus the exact comparison method in `plan.json` (`impact_summary`).
- Added, modified, deleted, copied, and renamed paths are read from `git diff --name-status -M`; renames record both `old_path` and `path`, and both paths participate in impact matching. Dirty and untracked working-tree files are always read from `git status --porcelain --untracked-files=all`.
- Each changed path is matched against every test's declared `paths` (exact file or directory prefix, normalized POSIX slashes).
- Mandatory scope is always retained: tests in policy `required_tiers`, carrying policy `required_tags`, or tagged `smoke` / `critical` remain selected and `required: true` even when no changed file maps to them.
- Conservative full-suite fallback (`fallback_reason` recorded in the plan) triggers when:
  - git history is unavailable, the project is not a repository, base/head cannot be resolved, or git diff/status fails;
  - a test present at base was deleted or changed from enabled to disabled at head;
  - the manifest file or policy file itself changed;
  - a global build/config file changed (defaults above, or manifest `fallback_globs`/`fallback_prefixes`);
  - any changed file matches zero declared test paths (unmapped).
- `plan.json` includes `impact_summary` with `base_sha`, `head_sha`, `comparison_method`, `changed_files`, `changes`, `fallback_reason`, `coverage_gaps`, `affected_contracts`, `unmapped_files`, `deleted_tests`, and `disabled_tests`. Per-test `selection_reason` / `exclusion_reason` record the rule that selected or excluded each test; `matched_changed_files` records the exact changed files that caused a selection.
- Coverage gaps list affected contracts with zero enabled tests mapped to them; they are reported in `plan.json` and `report.md` and never silently ignored.
- `testtube explain --plan PLAN --test TEST_ID` prints the decision, `selection_reason`/`exclusion_reason`, matching changed files, plan fallback reason, and policy/tag rule. New optional fields are omitted from the canonical plan hash payload when empty/default so v0.1 plans continue to verify.

## Advisory Proposals (`testtube propose`, `--propose`)

- `testtube propose --project DIR --manifest FILE [--policy FILE] [--base REF] [--head REF] [--plan PLAN] [--out FILE]` emits deterministic, structured advisory proposals as JSON. It works from a manifest alone (coverage gaps), from `--base`/`--head` impact analysis (coverage gaps + unmapped changed files), or from a frozen `--plan` (`impact_summary`).
- Proposal payloads use `schema_version: 1` and match `schemas/proposals.schema.json`:
  - top level: `advisory_only: true`, `project`, `manifest_hash`, `plan_hash`, `coverage_gaps`, `unmapped_files`, `proposal_count`, `proposals`;
  - each proposal: `id` / `proposal_id`, `kind` (`coverage_gap` or `unmapped_change`), `suggested_test_id`, `target_paths`, `contracts`, `rationale`, `confidence` (0..1 heuristic), and `advisory_only: true`.
- Proposals are strictly non-authoritative: they never auto-enable tests, never modify manifests or policies, and never change plan selection, plan hashes, or verification gate verdicts. Suggested test IDs are deterministic (`PROP-COVERAGE-...`, `PROP-UNMAPPED-...`).
- `plan --propose` attaches the advisory `proposals` object to stdout and the plan file (outside the canonical hash payload) and can write a separate file with `--proposals-out FILE`. `explain --propose` adds `proposals` to the explanation JSON (optionally with `--manifest FILE` for richer target paths). `report.md` renders an "Advisory Proposals (Non-Authoritative)" section when proposals exist.

## Execution Evidence Rules

- `PASS` requires affirmative evidence: exit code `0`, at least one executed case, at least one passed case, and zero failed cases. Inconsistent evidence yields `INCONCLUSIVE`.
- `KNOWN_FAIL` is derived exclusively by the verifier from a raw `FAIL` plus an active policy rule; a raw `KNOWN_FAIL` in results is rejected as invalid evidence.
- CTest targets reported as `disabled`/`notrun` in the JUnit report are counted as disabled, never as passed. A required test whose matched targets were disabled or missing from the report cannot report `PASS`.
- Discovered CTest targets are reconciled against executed JUnit cases; partial execution yields `ERROR`.
- Subprocess output is drained on daemon threads into hard-capped buffers, so excessive output cannot exhaust runner memory; truncation is recorded on the result. Completion waits for output pipe EOF as well as process exit, so a launcher is not reported complete while children holding its output handles are still running. The bytecode cache is redirected into the fresh isolated directory and cache writing is disabled, so executions always reflect current source. CTest discovery JSON uses a dedicated larger capture cap (16 MiB) than persisted logs.

## Policy (`testtube.policy.json`)

- `schema_version`: must be integer `1`.
- `name`: policy label.
- `tier`: default target tier.
- `require_clean_tree`: if `true`, dirty git trees yield `INCONCLUSIVE` and `release_eligible: false`. A project without git provenance (not a repository, or unresolvable HEAD) also yields `INCONCLUSIVE` under this flag.
- `allow_known_failures`: if `true` (and `require_release_eligible` is `false`), active known failures produce `DEV_EXCEPTION` instead of `FAIL`. They never produce `PASS`.
- `require_release_eligible`: if `true`, prevents `DEV_EXCEPTION`, requires a clean unchanged snapshot, an established candidate SHA, and git source provenance.
- `required_tiers` / `required_tags`: force inclusion and `required: true` status. The verifier independently re-checks this coverage from the plan and rejects plans that exclude or under-declare mandated tests.
- `known_failures`: list of `{test_id, issue, baseline_sha?, expires?, reason?}` where `expires` is `YYYY-MM-DD`. A rule with `baseline_sha` only applies to runs whose plan baseline matches it exactly.
- `global_budget_seconds`: cumulative run time budget, shared by CTest discovery and execution.

Clean-tree and release policies require recorded success from Git status checks before and after execution.
Older run results without this evidence can still pass policies that permit dirty trees, but cannot establish release eligibility.
Rerun the checks to obtain release evidence.

## Policy Binding

A plan records the hash of the policy it was built with. Verification fails closed (`INCONCLUSIVE`) when:

- the plan is bound to a different policy than the one supplied to `verify`, or
- the plan is unbound (built without `--policy`) while the verification policy declares mandatory requirements (`required_tiers`, `required_tags`, or `require_release_eligible`).

Always build plans with the same policy file you intend to verify against (the `check` command does this automatically).
