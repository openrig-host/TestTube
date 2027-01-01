# Fanfare Integration Guide

Fanfare (`https://github.com/openrig-host/fanfare`) is the first reference application for TestTube.

## Repository Boundary

- TestTube owns generic CLI, schemas, execution adapters, selection, and policy evaluation.
- Fanfare owns its native C++ tests, contract specs (`Source/docs/specs/current/`), fixtures, and `qa/testtube/manifest.json` + `qa/testtube/policy.json`.
- Always run integration work in a dedicated Fanfare checkout/worktree (e.g. `qa/testtube-integration`) so active remediation branches stay untouched.

## Out-of-Tree Build and Run

```powershell
# Configure and build only the headless selftest target
cmake -S C:\fanfare-testtube -B C:\fanfare-testtube-build -G "Visual Studio 18 2026" -DJUCE_ROOT=C:/JUCE
cmake --build C:\fanfare-testtube-build --config Release --target selftest -- /m

# Verify discovery and run Fanfare Tier 0/1 checks via TestTube
$env:PYTHONPATH = "y:\Antigravity\TestTube\src"
python -m testtube doctor `
  --project C:\fanfare-testtube `
  --manifest C:\fanfare-testtube\qa\testtube\manifest.json `
  --build-dir C:\fanfare-testtube-build `
  --config Release

python -m testtube check `
  --project C:\fanfare-testtube `
  --manifest C:\fanfare-testtube\qa\testtube\manifest.json `
  --policy C:\fanfare-testtube\qa\testtube\policy.json `
  --tier pr `
  --build-dir C:\fanfare-testtube-build `
  --config Release
```

## Existing Fanfare CTest Targets

- `selftest_unit` (`selftest --unit`)
- `selftest_offline_render` (`selftest --offline-render`)
- `audio_path_scan` (`tools/scan_audio_path.py`)

See [Milestone 0 Charter](milestones/milestone-0-charter.md) for the full issue-to-test traceability ledger.
