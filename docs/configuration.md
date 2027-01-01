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

## Policy (`testtube.policy.json`)

- `schema_version`: must be integer `1`.
- `name`: policy label.
- `tier`: default target tier.
- `require_clean_tree`: if `true`, dirty git trees yield `INCONCLUSIVE` and `release_eligible: false`.
- `allow_known_failures`: if `true` (and `require_release_eligible` is `false`), active known failures produce `DEV_EXCEPTION` instead of `FAIL`. They never produce `PASS`.
- `require_release_eligible`: if `true`, prevents `DEV_EXCEPTION` and requires a clean unchanged snapshot.
- `required_tiers` / `required_tags`: force inclusion and `required: true` status.
- `known_failures`: list of `{test_id, issue, baseline_sha?, expires?, reason?}` where `expires` is `YYYY-MM-DD`.
- `global_budget_seconds`: cumulative run time budget.
