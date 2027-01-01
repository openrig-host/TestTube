# Security Model

See [SECURITY.md](../SECURITY.md) for the vulnerability disclosure policy.

Key enforcement points in code:

- `src/testtube/contracts.py`:
  - Strict JSON type checking (`schema_version` rejects booleans).
  - Explicit argv arrays only; rejects shell wrapper executables.
  - Project-relative path validation blocks absolute paths, NUL bytes, and `..` traversal.
  - Output directory validation blocks filesystem roots.
- `src/testtube/core/adapters/base.py`:
  - `shell=False` always.
  - Isolated per-invocation temp directory via `TMP`, `TEMP`, `TESTTUBE_TMPDIR`.
  - Bounded process-tree termination on timeout (`taskkill /T /F /PID` on Windows, `killpg` on POSIX).
- `src/testtube/constants.py` and `src/testtube/core/artifacts.py`:
  - Caps persisted stdout/stderr logs at `262144` bytes.
  - Redacts common bearer tokens, GitHub PATs, API keys, query-string tokens, and `password=`/`token=` patterns before writing logs or receipts.
- `src/testtube/verify/evaluator.py`:
  - Verifies canonical SHA-256 hashes linking plan, manifest, candidate SHA, and policy.
  - Rejects duplicate test IDs, missing required results, unknown statuses, and zero-test plans.
