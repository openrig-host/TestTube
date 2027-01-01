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
  - Subprocess output is drained on daemon threads into hard-capped buffers, bounding runner memory regardless of child output volume; completion waits for pipe EOF so children holding output handles cannot be orphaned mid-run.
  - The Python bytecode cache is redirected into the isolated directory (`PYTHONPYCACHEPREFIX`) and cache writing is disabled (`PYTHONDONTWRITEBYTECODE`), so stale bytecode can never mask source changes.

Known limitation: if a detached grandchild keeps an output pipe open after the root process has already exited, the run is marked `TIMEOUT` when the budget expires, but the grandchild itself may survive — Windows cannot tree-kill via an exited root PID (`taskkill /T` needs a live root), and the termination helper skips already-exited roots. The gate still fails closed (`TIMEOUT`, never `PASS`); only process cleanup is incomplete. Hardening (e.g., job objects on Windows, process-group kill on POSIX) is a candidate follow-up.
- `src/testtube/constants.py` and `src/testtube/core/artifacts.py`:
  - Caps persisted stdout/stderr logs at `262144` bytes.
  - Redacts common bearer tokens, GitHub PATs, API keys, query-string tokens, and `password=`/`token=` patterns before writing logs or receipts.
  - Artifact digests hash the exact executables the adapters recorded as invoked, not hardcoded build-tree filenames.
- `src/testtube/adapt/proposals.py`:
  - Advisory-only by construction: reads `coverage_gaps`, unmapped changed files, and manifest contracts/tests; never enables tests, mutates manifests/policies, or alters plan hashes or gate verdicts. Emits deterministic JSON validated by `schemas/proposals.schema.json` with `advisory_only: true`.
- `src/testtube/verify/evaluator.py`:
  - Verifies canonical SHA-256 hashes linking plan, manifest, candidate SHA, and policy.
  - Enforces policy binding: unbound plans cannot be verified against policies with mandatory requirements, and bound plans must match the verification policy hash.
  - Independently re-validates mandatory tier/tag coverage from the plan's own records.
  - Rejects inconsistent result evidence (PASS without executed cases or with nonzero exit, raw KNOWN_FAIL, unsupported FAIL) and requires git provenance plus a known candidate SHA for release eligibility.
  - Rejects duplicate test IDs, missing required results, unknown statuses, and zero-test plans.
