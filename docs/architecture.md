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
   - `planner.py`: deterministic tier ordering, explicit selection/exclusion rationale, hashed `RunPlan`, and `explain_test`.
   - Planned in v0.2: `git_diff.py`, `impact.py`, and `proposals.py`.
3. `testtube.verify`:
   - `policy.py`: policy helpers and ISO-date expiration checks for `known_failures`.
   - `evaluator.py`: pure fail-closed gate evaluator producing `VerificationReceipt`.
   - `report.py`: writers for `receipt.json`, `junit.xml`, and `report.md`.

Data validation and canonical SHA-256 hashing live in `contracts.py`; shared enums, exit codes, and redaction regexes live in `constants.py`; frozen dataclasses live in `models.py`.
