# TestTube

An open-source, change-aware software testing framework that combines automated test execution, adaptive regression testing, and independent verification. Designed for both human and AI-assisted development workflows.

## Status

**v0.1.2 (Alpha):** Milestone 0 (charter and Fanfare traceability ledger) and Milestone 1 (Core execution + minimal Verify + static tier planner) are implemented. v0.1.1 remediated all findings from the first independent audit (policy binding, mandatory coverage, CTest disabled-target handling, evidence validation, provenance, artifact hashing, bounded capture, gate-consistent JUnit); v0.1.2 remediated the retest findings (pipe-EOF completion semantics, stale-bytecode reads, discovery capture cap, fixture artifact coverage). 59 selftests. Git-diff impact analysis (Adapt v0.2), optional AI-assisted coverage proposals (v0.3), and bounded repair loops (v0.4) are planned follow-ups.

## Three Components

```text
+-------------------+      +-------------------+      +-------------------+
|       Core        |      |       Adapt       |      |      Verify       |
|-------------------|      |-------------------|      |-------------------|
| Discovery         | ---> | Ordered RunPlan   | ---> | Frozen Policy     |
| Command & CTest   |      | Tier selection    |      | Fail-closed gate  |
| Isolated Runner   |      | Selection reasons |      | JSON/JUnit/MD     |
+-------------------+      +-------------------+      +-------------------+
```

- **Core:** deterministic execution, `command` and `ctest` adapters, bounded timeouts with process-tree cleanup, log capping, secret redaction, and normalized artifacts.
- **Adapt:** currently provides deterministic static tier planning (`smoke`, `pr`, `nightly`, `release`, `all`) and `explain`. Change-aware git-diff impact analysis lands in v0.2.
- **Verify:** evaluates run results against a frozen policy using strict fail-closed precedence (`FAIL` > `INCONCLUSIVE` > `DEV_EXCEPTION` > `PASS`) and emits `receipt.json`, `junit.xml`, and `report.md`.

## What TestTube Does

TestTube helps teams verify software changes with repeatable tests and clear evidence. It brings existing test tools together, identifies tests relevant to a change, and records the results against the code and requirements being checked.

For Fanfare, TestTube is being developed to support automated MIDI, audio, persistence, concurrency and regression testing. As the project grows, it can incorporate AI-assisted analysis and broader verification workflows.

Every result should show what was tested, what passed or failed, and what remains unverified.

## Quickstart (No External Dependencies, No AI Required)

Requires Python 3.10+ (standard library only).

```powershell
# Optional editable install
python -m pip install -e .

# Or run directly from the repo checkout
$env:PYTHONPATH = "src"

# 1. Inspect toolchain, manifest, and discovery
python -m testtube doctor --project examples/minimal --manifest examples/minimal/testtube.manifest.json

# 2. Run the minimal PR suite (expect exit 0, gate PASS)
python -m testtube check `
  --project examples/minimal `
  --manifest examples/minimal/testtube.manifest.json `
  --policy examples/minimal/testtube.policy.json `
  --tier pr

# 3. Run the release tier without hardware-loopback capability (expect exit 2, gate INCONCLUSIVE)
python -m testtube check `
  --project examples/minimal `
  --manifest examples/minimal/testtube.manifest.json `
  --policy examples/minimal/testtube.release.policy.json `
  --tier release
```

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Gate `PASS` |
| `1` | Gate `FAIL` (contract violation, crash, timeout, flaky, or disallowed known failure) |
| `2` | Gate `INCONCLUSIVE` or `DEV_EXCEPTION` (missing capability, zero tests, tampered hashes, dirty tree on release policy, runner error) |
| `3` | Configuration or infrastructure error |

## Running TestTube Selftests

```powershell
python -m unittest discover -s tests -v
```

## Supported Platforms and Adapters (v0.1)

| Area | Support |
| --- | --- |
| OS | Windows (verified locally), macOS and Linux (covered by CI workflow) |
| Python | 3.10+ stdlib only |
| Adapters | `command` (explicit argv array), `ctest` (JSON-v1 discovery + JUnit XML execution) |
| Reports | `receipt.json` (authoritative), `junit.xml`, `report.md` |

## Documentation

- [Architecture](docs/architecture.md)
- [Configuration](docs/configuration.md)
- [Test Oracles and Gate Precedence](docs/test-oracles.md)
- [Security Model](docs/security-model.md)
- [Fanfare Integration](docs/fanfare-integration.md)
- [Milestone 0 Charter](docs/milestones/milestone-0-charter.md)

## License

GNU General Public License v3.0. See [LICENSE](LICENSE).
