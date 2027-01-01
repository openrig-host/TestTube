# Contributing to TestTube

TestTube keeps its generic core small, deterministic, and independent of any single reference application.

## Rules

1. Keep the runtime dependency-free on Python 3.10+ standard library unless a clear platform requirement justifies a pinned dependency.
2. Never put application-specific paths, types, or pass criteria into `src/testtube/`. Project knowledge belongs in project-owned manifests and native test harnesses.
3. Preserve fail-closed semantics: zero matched tests, zero executed cases, missing required capabilities, duplicate IDs, and hash mismatches must never report `PASS`.
4. Add focused `unittest` coverage under `tests/` for every new invariant or failure mode.
5. Do not commit proprietary fixtures, third-party assets, secrets, or generated run directories.

## Local Verification

```powershell
python -m unittest discover -s tests -v
```
