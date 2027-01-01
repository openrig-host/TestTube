# TestTube

An open-source, change-aware software testing framework that combines automated test execution, adaptive regression testing, and independent verification. Designed for both human and AI-assisted development workflows.

## Status

**v0.3.0 (Alpha):** Milestone 0 (charter and Fanfare traceability ledger), Milestone 1 (Core execution + minimal Verify + static tier planner), Milestone 2 (change-aware Adapt), and Milestone 3 (advisory coverage proposals) are implemented. v0.1.1 remediated all findings from the first independent audit (policy binding, mandatory coverage, CTest disabled-target handling, evidence validation, provenance, artifact hashing, bounded capture, gate-consistent JUnit); v0.1.2 remediated the retest findings (pipe-EOF completion semantics, stale-bytecode reads, discovery capture cap, fixture artifact coverage). v0.2 adds git-diff impact selection, rename/deletion and dirty/untracked detection, mandatory scope retention, conservative full-suite fallback, coverage-gap reporting, and explainable per-test rationale. v0.3 adds deterministic advisory-only coverage proposals (`propose`, `--propose`) that never mutate manifests/policies or alter plan hashes or gate verdicts. 88 selftests. Bounded repair loops (v0.4) are a planned follow-up.

## Three Components

```text
+-------------------+      +-------------------+      +-------------------+
|       Core        |      |       Adapt       |      |      Verify       |
|-------------------|      |-------------------|      |-------------------|
| Discovery         | ---> | Ordered RunPlan   | ---> | Frozen Policy     |
| Command & CTest   |      | Tier + git impact |      | Fail-closed gate  |
| Isolated Runner   |      | Selection reasons |      | JSON/JUnit/MD     |
+-------------------+      +-------------------+      +-------------------+
```

- **Core:** deterministic execution, `command` and `ctest` adapters, bounded timeouts with process-tree cleanup, log capping, secret redaction, and normalized artifacts.
- **Adapt:** deterministic static tier planning (`smoke`, `pr`, `nightly`, `release`, `all`), plus change-aware impact selection from `--base`/`--head` git diffs: path/contract mapping, rename/deletion and dirty/untracked detection, mandatory smoke/critical and policy scope retention, conservative full-suite fallback with an explicit reason, coverage-gap reporting, `explain`, and deterministic advisory-only coverage proposals (stdlib-only, zero network/API dependencies).
- **Verify:** evaluates run results against a frozen policy using strict fail-closed precedence (`FAIL` > `INCONCLUSIVE` > `DEV_EXCEPTION` > `PASS`) and emits `receipt.json`, `junit.xml`, and `report.md` (including the impact summary and advisory proposals when present).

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

## Change-Aware Planning

Supply `--base` and/or `--head` to select only tests affected by changed files (omitted refs default to `HEAD`):

```powershell
$env:PYTHONPATH = "src"
python -m testtube plan `
  --project examples/minimal `
  --manifest examples/minimal/testtube.manifest.json `
  --policy examples/minimal/testtube.policy.json `
  --base HEAD~1 `
  --head HEAD `
  --out plan.json

python -m testtube explain --plan plan.json --test MIN-T-001
```

Impact analysis maps added, modified, deleted, renamed, dirty, and untracked paths to each test's declared `paths` (exact file or directory prefix). Mandatory scope (policy `required_tiers`/`required_tags`, plus tests tagged `smoke` or `critical`) is always retained. If the manifest or policy changed, a global build/config file changed (for example `CMakeLists.txt`, `pyproject.toml`, `.github/workflows/*`, or configured `fallback_globs`/`fallback_prefixes`), an unmapped file changed, a test was deleted or disabled, or git history is unavailable, the plan fails closed to the full enabled suite with an explicit `fallback_reason`. Affected contracts with zero enabled tests are reported in `coverage_gaps` in `plan.json` and `report.md`.

## Advisory Coverage Proposals

`testtube propose` inspects coverage gaps, unmapped changed files, and manifest contracts/tests to emit deterministic, structured advisory proposals. Proposals are strictly non-authoritative: they never enable tests, never edit manifests or policies, and never change plan hashes or gate verdicts.

```powershell
$env:PYTHONPATH = "src"
python -m testtube propose `
  --project examples/minimal `
  --manifest examples/minimal/testtube.manifest.json `
  --policy examples/minimal/testtube.policy.json `
  --base HEAD~1 `
  --head HEAD `
  --out proposals.json

python -m testtube plan --project examples/minimal --manifest examples/minimal/testtube.manifest.json --policy examples/minimal/testtube.policy.json --out plan.json --propose
python -m testtube explain --plan plan.json --test MIN-T-001 --propose
```

Each proposal carries `suggested_test_id`, `target_paths`, `rationale`, `confidence`, and `advisory_only: true`, validated by `schemas/proposals.schema.json`. `report.md` includes an "Advisory Proposals (Non-Authoritative)" section when proposals are available.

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

## Supported Platforms and Adapters (v0.3)

| Area | Support |
| --- | --- |
| OS | Windows (verified locally), macOS and Linux (covered by CI workflow) |
| Python | 3.10+ stdlib only |
| Adapters | `command` (explicit argv array), `ctest` (JSON-v1 discovery + JUnit XML execution) |
| Reports | `receipt.json` (authoritative), `junit.xml`, `report.md`, `proposals.json` (advisory only) |

## Documentation

- [Architecture](docs/architecture.md)
- [Configuration](docs/configuration.md)
- [Test Oracles and Gate Precedence](docs/test-oracles.md)
- [Security Model](docs/security-model.md)
- [Fanfare Integration](docs/fanfare-integration.md)
- [Milestone 0 Charter](docs/milestones/milestone-0-charter.md)

## License

GNU General Public License v3.0. See [LICENSE](LICENSE).
