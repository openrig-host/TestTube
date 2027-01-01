# Configuration Reference (Schema v1)

Formal JSON Schemas live in `schemas/manifest.schema.json`, `schemas/policy.schema.json`, `schemas/plan.schema.json`, and `schemas/receipt.schema.json`.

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
  - `cwd`, `build_dir`, `paths`: project-relative paths with no `..` traversal. Out-of-tree CMake build directories are passed via CLI `--build-dir`.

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
