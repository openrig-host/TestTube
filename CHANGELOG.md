# Changelog

## 0.1.0 — 2027-01-01

- Milestone 0: charter, architecture decisions, and initial Fanfare traceability ledger (`docs/milestones/milestone-0-charter.md`).
- Core: strict v1 manifest/policy/plan validation and JSON Schemas (`schemas/`), `command` and `ctest` adapters, isolated subprocess runner with bounded process-tree termination, log capping, and secret redaction.
- Adapt: deterministic static tier planner (`smoke`, `pr`, `nightly`, `release`, `all`) and `explain`.
- Verify: fail-closed evaluator enforcing integrity hashes, zero-test guard, active/expired `known_failures`, clean-tree/release eligibility checks, and JSON/JUnit/Markdown report output.
- CLI: `doctor`, `discover`, `baseline`, `plan`, `run`, `verify`, `check`, `explain`.
- Added `examples/minimal`, `unittest` selftest suite, documentation, and cross-platform CI workflow.
