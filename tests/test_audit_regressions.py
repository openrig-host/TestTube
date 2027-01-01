"""Permanent regression tests for the independent TestTube audit findings.

Covers P0-01 (policy binding bypass), P0-02 (disabled CTest target reported as
PASS), P0-03 (inconsistent result evidence), P0-04 (policy-required tiers not
enforced), and P1-01..P1-07 (provenance, artifact hashing, discovery budget,
execution reconciliation, known-failure baseline pinning, bounded capture,
JUnit gate integrity).
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.adapt.planner import build_plan
from testtube.cli import main as cli_main
from testtube.constants import (
    MAX_LOG_BYTES,
    SCHEMA_VERSION,
    AdapterKind,
    ExitCode,
    GateState,
    TestStatus,
)
from testtube.contracts import canonical_sha256, parse_manifest, parse_plan, parse_policy
from testtube.core.adapters.base import AdapterContext, run_subprocess_isolated
from testtube.core.adapters.ctest import CTestAdapter, parse_junit_xml
from testtube.core.artifacts import compute_artifact_digest
from testtube.core.runner import execute_plan
from testtube.models import ExcludedTest
from testtube.verify.evaluator import evaluate_run
from testtube.verify.report import render_junit_xml


def _command_manifest(tiers=("pr", "pr"), requireds=(True, True), tags=((), ())):
    tests = []
    for idx, (tier, required, test_tags) in enumerate(zip(tiers, requireds, tags), start=1):
        tests.append(
            {
                "id": f"T-{idx}",
                "contracts": ["C.1"],
                "adapter": "command",
                "command": ["${PYTHON}", "-c", "pass"],
                "tier": tier,
                "required": required,
                "tags": list(test_tags),
            }
        )
    return parse_manifest(
        {
            "schema_version": 1,
            "project": "audit-regression",
            "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
            "tests": tests,
        }
    )


def _ctest_manifest(test_id="T-CTEST", selector=".*", tier="pr", required=True):
    return parse_manifest(
        {
            "schema_version": 1,
            "project": "audit-regression",
            "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
            "tests": [
                {
                    "id": test_id,
                    "contracts": ["C.1"],
                    "adapter": "ctest",
                    "native_selector": selector,
                    "tier": tier,
                    "required": required,
                }
            ],
        }
    )


def _plan(manifest, tier="pr", policy=None, baseline="base1111", candidate="cand2222"):
    return build_plan(
        manifest,
        tier=tier,
        baseline_sha=baseline,
        candidate_sha=candidate,
        policy=policy,
    )


def _pass_entry(test_id, **overrides):
    entry = {
        "test_id": test_id,
        "contracts": ["C.1"],
        "required": True,
        "status": "PASS",
        "exit_code": 0,
        "executed_cases": 1,
        "passed_cases": 1,
        "failed_cases": 0,
        "skipped_cases": 0,
        "duration_seconds": 0.01,
        "reason": "",
    }
    entry.update(overrides)
    return entry


def _results(plan, entries, pre_env_overrides=None):
    pre_env = {
        "tree_dirty": False, "is_git_repo": True, "head_sha": plan.candidate_sha, "git_status_ok": True
    }
    if pre_env_overrides:
        pre_env.update(pre_env_overrides)
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": "reg-run",
        "plan_hash": plan.plan_hash,
        "manifest_hash": plan.manifest_hash,
        "candidate_sha": plan.candidate_sha,
        "snapshot_changed": False,
        "pre_env": pre_env,
        "post_env": dict(pre_env),
        "runner_errors": [],
        "results": entries,
    }


def _write_fake_ctest(
    directory: Path,
    tests: list[str],
    junit_cases: tuple[str, ...] = (),
    disabled: tuple[str, ...] = (),
    commands: dict[str, str] | None = None,
    discovery_sleep: float = 0.0,
    exit_code: int = 0,
) -> Path:
    """Fake ctest: JSON-v1 discovery plus a JUnit report with realistic case names."""
    commands = commands or {}
    tests_json = json.dumps(
        {
            "tests": [
                {"name": name, "command": [commands.get(name, name)]} for name in tests
            ]
        }
    )
    parts = ['<?xml version="1.0" encoding="UTF-8"?><testsuite name="fake">']
    for name in junit_cases:
        parts.append(f'<testcase name="{name}" time="0.01"/>')
    for name in disabled:
        parts.append(f'<testcase name="{name}" time="0" status="disabled"/>')
    parts.append("</testsuite>")
    junit_xml = "".join(parts)
    script = directory / "fake_ctest.py"
    script.write_text(
        "import sys, time\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        'if "--show-only=json-v1" in args:\n'
        f"    time.sleep({discovery_sleep!r})\n"
        f"    print({tests_json!r})\n"
        "    raise SystemExit(0)\n"
        'if "--output-junit" in args:\n'
        "    idx = args.index('--output-junit')\n"
        f"    Path(args[idx + 1]).write_text({junit_xml!r}, encoding='utf-8')\n"
        f"    raise SystemExit({exit_code!r})\n"
        "raise SystemExit(2)\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        wrapper = directory / "fake_ctest.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return wrapper
    wrapper = directory / "fake_ctest.sh"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper


def _ctx(root: Path) -> AdapterContext:
    logs_dir = root / "logs"
    native_dir = root / "native"
    logs_dir.mkdir(exist_ok=True)
    native_dir.mkdir(exist_ok=True)
    return AdapterContext(
        project_root=root,
        build_dir=root,
        build_config="",
        available_capabilities=frozenset({"ctest"}),
        logs_dir=logs_dir,
        native_dir=native_dir,
    )


class TestP001PolicyBinding(unittest.TestCase):
    def test_unbound_plan_rejected_by_mandated_policy(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy(
            {
                "schema_version": 1,
                "name": "rel",
                "required_tiers": ["pr"],
                "require_release_eligible": True,
            }
        )
        plan = _plan(manifest, policy=None)
        receipt = evaluate_run(
            plan, _results(plan, [_pass_entry("T-1"), _pass_entry("T-2")]), policy
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertFalse(receipt.release_eligible)
        self.assertTrue(any("not bound" in err for err in receipt.integrity_errors))

    def test_plan_bound_to_different_policy_rejected(self) -> None:
        manifest = _command_manifest()
        policy_a = parse_policy({"schema_version": 1, "name": "a", "required_tiers": ["pr"]})
        policy_b = parse_policy({"schema_version": 1, "name": "b", "required_tiers": ["pr"]})
        plan = _plan(manifest, policy=policy_a)
        receipt = evaluate_run(
            plan, _results(plan, [_pass_entry("T-1"), _pass_entry("T-2")]), policy_b
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("Policy hash differs" in err for err in receipt.integrity_errors))

    def test_cli_plan_run_verify_release_bypass_closed(self) -> None:
        """The audit's P0-01 repro: plan without policy, run, verify with release policy."""
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "minimal"
            shutil.copytree(ROOT / "examples" / "minimal", project)
            manifest = project / "testtube.manifest.json"
            pr_policy = project / "testtube.policy.json"
            rel_policy = project / "testtube.release.policy.json"
            plan_path = Path(tmp) / "plan.json"
            run_dir = Path(tmp) / "run"

            rc = cli_main(
                [
                    "plan",
                    "--project",
                    str(project),
                    "--manifest",
                    str(manifest),
                    "--tier",
                    "pr",
                    "--out",
                    str(plan_path),
                ]
            )
            self.assertEqual(rc, int(ExitCode.PASS))
            rc = cli_main(
                ["run", "--plan", str(plan_path), "--project", str(project), "--out", str(run_dir)]
            )
            self.assertEqual(rc, int(ExitCode.PASS))

            for policy_path in (rel_policy, pr_policy):
                rc = cli_main(
                    ["verify", "--run", str(run_dir), "--policy", str(policy_path)]
                )
                self.assertEqual(rc, int(ExitCode.INCONCLUSIVE))
                receipt = json.loads((run_dir / "receipt.json").read_text(encoding="utf-8"))
                self.assertEqual(receipt["gate"], "INCONCLUSIVE")
                self.assertFalse(receipt["release_eligible"])
                self.assertTrue(
                    any("not bound" in err for err in receipt["integrity_errors"]),
                    f"expected binding error for {policy_path.name}",
                )


class TestP002DisabledCTestTarget(unittest.TestCase):
    def test_junit_parser_counts_disabled_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.xml"
            path.write_text(
                '<?xml version="1.0" encoding="UTF-8"?><testsuite name="t">'
                '<testcase name="ok" time="0.1"/>'
                '<testcase name="dis" time="0" status="disabled"/>'
                "</testsuite>",
                encoding="utf-8",
            )
            counts = parse_junit_xml(path)
        self.assertEqual(counts.passed, 1)
        self.assertEqual(counts.disabled, 1)
        self.assertEqual(counts.executed, 1)
        self.assertEqual(counts.case_names, ("ok",))
        self.assertEqual(counts.disabled_names, ("dis",))

    def test_disabled_required_target_prevents_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = _write_fake_ctest(
                root,
                ["unit_ok", "unit_dis"],
                junit_cases=("unit_ok",),
                disabled=("unit_dis",),
            )
            manifest = _ctest_manifest(selector="unit_")
            adapter = CTestAdapter(ctest_executable=str(fake))
            result = adapter.execute(manifest.tests[0], True, _ctx(root), 30.0)
            self.assertEqual(result.status, TestStatus.SKIPPED)
            self.assertIn("disabled", result.reason)
            self.assertEqual(result.passed_cases, 1)
            self.assertEqual(result.executed_cases, 1)

            policy = parse_policy({"schema_version": 1, "name": "p"})
            plan = _plan(manifest, policy=policy)
            results = execute_plan(
                plan,
                root,
                root / "run",
                build_dir=root,
                adapters={AdapterKind.CTEST: adapter},
            )
            receipt = evaluate_run(plan, results.to_dict(), policy)
            self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
            self.assertFalse(receipt.release_eligible)

    def test_partial_execution_is_reconciled(self) -> None:
        """P1-04: a selector whose targets only partially executed must not PASS."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = _write_fake_ctest(root, ["alpha", "beta"], junit_cases=("alpha",))
            manifest = _ctest_manifest(selector="a")
            adapter = CTestAdapter(ctest_executable=str(fake))
            result = adapter.execute(manifest.tests[0], True, _ctx(root), 30.0)
            self.assertEqual(result.status, TestStatus.ERROR)
            self.assertIn("beta", result.reason)
            self.assertIn("missing", result.reason.lower())


class TestP003EvidenceValidation(unittest.TestCase):
    def _evaluate(self, entries):
        manifest = _command_manifest()
        policy = parse_policy({"schema_version": 1, "name": "p"})
        plan = _plan(manifest, policy=policy)
        return evaluate_run(plan, _results(plan, entries), policy)

    def test_pass_with_zero_executed_cases_rejected(self) -> None:
        receipt = self._evaluate(
            [_pass_entry("T-1", executed_cases=0, passed_cases=0), _pass_entry("T-2")]
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertFalse(receipt.release_eligible)
        self.assertTrue(
            any("Inconsistent PASS evidence" in err for err in receipt.integrity_errors)
        )

    def test_raw_known_fail_status_rejected(self) -> None:
        receipt = self._evaluate(
            [
                _pass_entry(
                    "T-1",
                    status="KNOWN_FAIL",
                    exit_code=1,
                    passed_cases=0,
                    failed_cases=1,
                ),
                _pass_entry("T-2"),
            ]
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("derived exclusively" in err for err in receipt.integrity_errors))

    def test_pass_with_nonzero_exit_code_rejected(self) -> None:
        receipt = self._evaluate([_pass_entry("T-1", exit_code=1), _pass_entry("T-2")])
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("exit_code=1" in err for err in receipt.integrity_errors))

    def test_fail_without_supporting_evidence_flagged(self) -> None:
        receipt = self._evaluate(
            [
                _pass_entry("T-1", status="FAIL", exit_code=0, passed_cases=0, failed_cases=0),
                _pass_entry("T-2"),
            ]
        )
        self.assertNotEqual(receipt.gate, GateState.PASS)
        self.assertTrue(
            any("Inconsistent FAIL evidence" in err for err in receipt.integrity_errors)
        )

    def test_passed_cases_exceeding_executed_rejected(self) -> None:
        receipt = self._evaluate([_pass_entry("T-1", passed_cases=5), _pass_entry("T-2")])
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("exceeds executed_cases" in err for err in receipt.integrity_errors))


class TestP004MandatoryTiers(unittest.TestCase):
    def test_planner_forces_required_for_policy_tier(self) -> None:
        """P0-04 repro: required:false test in a policy-required tier."""
        manifest = _command_manifest(
            tiers=("pr", "release"), requireds=(True, False)
        )
        policy = parse_policy(
            {
                "schema_version": 1,
                "name": "rel",
                "tier": "release",
                "required_tiers": ["pr", "release"],
                "require_release_eligible": True,
            }
        )
        plan = _plan(manifest, tier="release", policy=policy)
        by_id = {item.test.id: item for item in plan.selected}
        self.assertIn("T-2", by_id)
        self.assertTrue(by_id["T-2"].required)
        self.assertIn("policy", by_id["T-2"].selection_reason)

    def test_planner_forces_required_for_policy_tag(self) -> None:
        manifest = _command_manifest(
            tiers=("pr", "nightly"), requireds=(True, False), tags=((), ("hardware",))
        )
        policy = parse_policy(
            {"schema_version": 1, "name": "p", "required_tags": ["hardware"]}
        )
        plan = _plan(manifest, tier="pr", policy=policy)
        by_id = {item.test.id: item for item in plan.selected}
        self.assertIn("T-2", by_id)
        self.assertTrue(by_id["T-2"].required)

    def test_evaluator_rejects_underdeclared_requiredness(self) -> None:
        """A crafted plan (valid hash) that under-declares a mandated test."""
        manifest = _command_manifest()
        policy = parse_policy(
            {"schema_version": 1, "name": "p", "required_tiers": ["pr"]}
        )
        plan = _plan(manifest, policy=policy)
        crafted_selected = tuple(
            dataclasses.replace(item, required=False) if item.test.id == "T-2" else item
            for item in plan.selected
        )
        draft = dataclasses.replace(plan, selected=crafted_selected)
        crafted = dataclasses.replace(
            draft, plan_hash=canonical_sha256(draft.payload_without_hash())
        )
        receipt = evaluate_run(
            crafted, _results(crafted, [_pass_entry("T-1"), _pass_entry("T-2")]), policy
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("policy-mandated" in err for err in receipt.integrity_errors))

    def test_evaluator_rejects_excluded_required_tier(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy(
            {"schema_version": 1, "name": "p", "required_tiers": ["pr"]}
        )
        plan = _plan(manifest, policy=policy)
        crafted_selected = tuple(item for item in plan.selected if item.test.id != "T-2")
        crafted_excluded = plan.excluded + (
            ExcludedTest(test_id="T-2", tier="pr", reason="crafted exclusion", tags=()),
        )
        draft = dataclasses.replace(plan, selected=crafted_selected, excluded=crafted_excluded)
        crafted = dataclasses.replace(
            draft, plan_hash=canonical_sha256(draft.payload_without_hash())
        )
        receipt = evaluate_run(crafted, _results(crafted, [_pass_entry("T-1")]), policy)
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("policy-required tier" in err for err in receipt.integrity_errors))


class TestP101SourceProvenance(unittest.TestCase):
    def test_non_git_tree_blocks_release_policy(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy(
            {
                "schema_version": 1,
                "name": "rel",
                "require_clean_tree": True,
                "require_release_eligible": True,
                "required_tiers": ["pr"],
            }
        )
        plan = _plan(manifest, policy=policy)
        receipt = evaluate_run(
            plan,
            _results(
                plan,
                [_pass_entry("T-1"), _pass_entry("T-2")],
                pre_env_overrides={"is_git_repo": False, "head_sha": "unknown"},
            ),
            policy,
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertFalse(receipt.release_eligible)
        self.assertTrue(any("provenance" in err for err in receipt.integrity_errors))

    def test_non_git_tree_never_release_eligible(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy({"schema_version": 1, "name": "p"})
        plan = _plan(manifest, policy=policy)
        receipt = evaluate_run(
            plan,
            _results(
                plan,
                [_pass_entry("T-1"), _pass_entry("T-2")],
                pre_env_overrides={"is_git_repo": False, "head_sha": "unknown"},
            ),
            policy,
        )
        self.assertEqual(receipt.gate, GateState.PASS)
        self.assertFalse(receipt.release_eligible)

    def test_unknown_candidate_sha_blocks_release_policy(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy(
            {
                "schema_version": 1,
                "name": "rel",
                "require_release_eligible": True,
                "required_tiers": ["pr"],
            }
        )
        plan = _plan(manifest, policy=policy, candidate="unknown")
        receipt = evaluate_run(
            plan, _results(plan, [_pass_entry("T-1"), _pass_entry("T-2")]), policy
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("candidate SHA" in err for err in receipt.integrity_errors))


class TestP105KnownFailureBaselinePin(unittest.TestCase):
    def test_pinned_rule_does_not_apply_to_other_baselines(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy(
            {
                "schema_version": 1,
                "name": "dev",
                "allow_known_failures": True,
                "known_failures": [
                    {
                        "test_id": "T-2",
                        "issue": "FF-999",
                        "baseline_sha": "aaa",
                        "expires": "2027-12-31",
                    }
                ],
            }
        )
        entries = [
            _pass_entry("T-1"),
            _pass_entry("T-2", status="FAIL", exit_code=1, passed_cases=0, failed_cases=1),
        ]
        other_baseline = _plan(manifest, policy=policy, baseline="bbb")
        receipt = evaluate_run(
            other_baseline, _results(other_baseline, entries), policy, today=date(2027, 1, 1)
        )
        self.assertEqual(receipt.gate, GateState.FAIL)

        matching_baseline = _plan(manifest, policy=policy, baseline="aaa")
        receipt = evaluate_run(
            matching_baseline,
            _results(matching_baseline, entries),
            policy,
            today=date(2027, 1, 1),
        )
        self.assertEqual(receipt.gate, GateState.DEV_EXCEPTION)


class TestP102ArtifactProvenance(unittest.TestCase):
    def test_artifact_digest_covers_executed_executables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "bin" / "alpha.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"MZ-fake-binary-v1")
            fake = _write_fake_ctest(
                root, ["alpha"], junit_cases=("alpha",), commands={"alpha": str(exe)}
            )
            manifest = _ctest_manifest(selector="alpha")
            adapter = CTestAdapter(ctest_executable=str(fake))
            result = adapter.execute(manifest.tests[0], True, _ctx(root), 30.0)
            self.assertEqual(result.status, TestStatus.PASS)
            self.assertIn(str(exe.resolve()), result.artifact_paths)

            digest_v1 = compute_artifact_digest([Path(p) for p in result.artifact_paths])
            self.assertTrue(digest_v1)
            exe.write_bytes(b"MZ-fake-binary-v2")
            digest_v2 = compute_artifact_digest([Path(p) for p in result.artifact_paths])
            self.assertNotEqual(digest_v1, digest_v2)

            policy = parse_policy({"schema_version": 1, "name": "p"})
            plan = _plan(manifest, policy=policy)
            results = execute_plan(
                plan,
                root,
                root / "run",
                build_dir=root,
                adapters={AdapterKind.CTEST: adapter},
            )
            self.assertTrue(results.artifact_hash)
            self.assertEqual(
                results.artifact_hash,
                compute_artifact_digest(
                    [Path(p) for p in results.results[0].artifact_paths]
                ),
            )


class TestP103DiscoveryBudget(unittest.TestCase):
    def test_discovery_shares_the_test_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = _write_fake_ctest(root, ["alpha"], junit_cases=("alpha",), discovery_sleep=5.0)
            manifest = _ctest_manifest(selector="alpha")
            adapter = CTestAdapter(ctest_executable=str(fake))
            started = time.monotonic()
            result = adapter.execute(manifest.tests[0], True, _ctx(root), 1.0)
            elapsed = time.monotonic() - started
            self.assertEqual(result.status, TestStatus.ERROR)
            self.assertIn("timed out", result.reason.lower())
            self.assertLess(elapsed, 10.0, "discovery ignored the 1s test budget")


class TestP106BoundedCapture(unittest.TestCase):
    def test_subprocess_capture_is_capped_in_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outcome = run_subprocess_isolated(
                [sys.executable, "-c", "import sys; sys.stdout.write('A' * 400000)"],
                cwd=Path(tmp),
                timeout_seconds=60.0,
            )
            self.assertTrue(outcome.stdout_truncated)
            self.assertEqual(len(outcome.stdout), MAX_LOG_BYTES)


class TestP107JunitGateIntegrity(unittest.TestCase):
    def test_inconclusive_gate_renders_error_case(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy({"schema_version": 1, "name": "p"})
        plan = _plan(manifest, policy=policy)
        receipt = evaluate_run(
            plan,
            _results(
                plan,
                [
                    _pass_entry("T-1"),
                    _pass_entry(
                        "T-2",
                        status="SKIPPED",
                        exit_code=None,
                        executed_cases=0,
                        passed_cases=0,
                        skipped_cases=1,
                    ),
                ],
            ),
            policy,
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        root = ET.fromstring(render_junit_xml(receipt))
        self.assertGreaterEqual(int(root.attrib["errors"]), 1)
        names = [case.attrib.get("name") for case in root.iter("testcase")]
        self.assertIn("gate.integrity", names)

    def test_pass_gate_renders_no_gate_case(self) -> None:
        manifest = _command_manifest()
        policy = parse_policy({"schema_version": 1, "name": "p"})
        plan = _plan(manifest, policy=policy)
        receipt = evaluate_run(
            plan, _results(plan, [_pass_entry("T-1"), _pass_entry("T-2")]), policy
        )
        self.assertEqual(receipt.gate, GateState.PASS)
        root = ET.fromstring(render_junit_xml(receipt))
        self.assertEqual(int(root.attrib["errors"]), 0)
        names = [case.attrib.get("name") for case in root.iter("testcase")]
        self.assertNotIn("gate.integrity", names)


class TestPlanHashCompatibility(unittest.TestCase):
    def test_plan_hash_roundtrip_with_excluded_tags(self) -> None:
        manifest = _command_manifest(
            tiers=("pr", "nightly"), tags=(("math",), ("slow",))
        )
        plan = build_plan(manifest, tier="pr")
        self.assertTrue(plan.excluded)
        parsed = parse_plan(json.loads(json.dumps(plan.to_dict())))
        self.assertEqual(canonical_sha256(parsed.payload_without_hash()), plan.plan_hash)

    def test_legacy_plan_without_excluded_tags_still_verifies(self) -> None:
        """Plans hashed before excluded tags existed must not read as tampered."""
        manifest = _command_manifest(
            tiers=("pr", "nightly"), tags=((), ("slow",))
        )
        plan = build_plan(manifest, tier="pr")
        old_shape = json.loads(json.dumps(plan.payload_without_hash()))
        for entry in old_shape["excluded"]:
            entry.pop("tags", None)
        old_hash = canonical_sha256(old_shape)
        legacy_plan_json = dict(old_shape)
        legacy_plan_json["plan_hash"] = old_hash
        parsed = parse_plan(legacy_plan_json)
        self.assertEqual(canonical_sha256(parsed.payload_without_hash()), old_hash)


class TestRetestRunnerCompletion(unittest.TestCase):
    """Retest finding: a launcher must not be reported complete while a child
    that inherited its output handles is still running."""

    def test_launcher_waits_for_inheriting_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "child_done.marker"
            child = root / "child.py"
            child.write_text(
                "import time\n"
                "time.sleep(2)\n"
                f"open({str(marker)!r}, 'w').write('done')\n",
                encoding="utf-8",
            )
            launcher = root / "launcher.py"
            launcher.write_text(
                "import subprocess, sys\n"
                f"subprocess.Popen([sys.executable, {str(child)!r}])\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            started = time.monotonic()
            outcome = run_subprocess_isolated(
                [sys.executable, str(launcher)], cwd=root, timeout_seconds=15.0
            )
            elapsed = time.monotonic() - started
            self.assertFalse(outcome.timed_out)
            self.assertEqual(outcome.exit_code, 0)
            self.assertTrue(
                marker.is_file(),
                "runner returned before the inheriting child finished",
            )
            self.assertGreaterEqual(elapsed, 1.5)

    def test_inheriting_child_beyond_budget_is_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "child.pid"
            child = root / "child.py"
            child.write_text(
                "import os, time\n"
                f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            launcher = root / "launcher.py"
            launcher.write_text(
                "import subprocess, sys\n"
                f"subprocess.Popen([sys.executable, {str(child)!r}])\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            try:
                outcome = run_subprocess_isolated(
                    [sys.executable, str(launcher)], cwd=root, timeout_seconds=2.0
                )
                self.assertTrue(outcome.timed_out)
                self.assertIsNone(outcome.exit_code)
            finally:
                if pid_file.is_file():
                    pid = int(pid_file.read_text(encoding="utf-8").strip())
                    if os.name == "nt":
                        subprocess.run(
                            ["taskkill", "/F", "/PID", str(pid)],
                            capture_output=True,
                            check=False,
                        )
                    else:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except OSError:
                            pass


class TestRetestBytecodeIsolation(unittest.TestCase):
    """Retest finding: PYTHONDONTWRITEBYTECODE alone still allows reading a
    stale .pyc; the cache must be redirected so existing bytecode is never used."""

    def test_existing_stale_pyc_is_not_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "a.py"
            module.write_text("VALUE = 1\n", encoding="utf-8")
            main = root / "main.py"
            main.write_text(
                "import a, sys\nsys.stdout.write(str(a.VALUE))\n", encoding="utf-8"
            )
            env = os.environ.copy()
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            env.pop("PYTHONPYCACHEPREFIX", None)
            setup = subprocess.run(
                [sys.executable, str(main)],
                cwd=root,
                env=env,
                capture_output=True,
                check=False,
            )
            self.assertEqual(setup.stdout, b"1")
            pyc_cache = root / "__pycache__"
            self.assertTrue(any(pyc_cache.glob("a.*.pyc")), "setup did not create a pyc")

            # Same-size edit with the original timestamp: the existing pyc
            # still validates, so only cache redirection can prevent stale reads.
            original_ns = module.stat().st_mtime_ns
            module.write_text("VALUE = 2\n", encoding="utf-8")
            os.utime(module, ns=(original_ns, original_ns))

            outcome = run_subprocess_isolated(
                [sys.executable, str(main)], cwd=root, timeout_seconds=30.0
            )
            self.assertEqual(
                outcome.stdout,
                b"2",
                f"stale bytecode was read instead of current source: {outcome.stdout!r}",
            )


class TestRetestDiscoveryCapture(unittest.TestCase):
    """Retest finding: the persisted-log cap must not limit CTest discovery."""

    def test_large_discovery_json_within_extended_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ["target_alpha"] + [f"load_{i:04d}_" + "x" * 90 for i in range(3000)]
            fake = _write_fake_ctest(root, names, junit_cases=("target_alpha",))
            manifest = _ctest_manifest(selector="target_alpha")
            adapter = CTestAdapter(ctest_executable=str(fake))
            item = adapter.discover(manifest.tests[0], _ctx(root))
            self.assertTrue(item.found, item.reason)
            self.assertEqual(item.matched_targets, ("target_alpha",))
            result = adapter.execute(manifest.tests[0], True, _ctx(root), 30.0)
            self.assertEqual(result.status, TestStatus.PASS, result.reason)


class TestRetestFixtureArtifacts(unittest.TestCase):
    """Retest finding: CTest fixture executables that run alongside matched
    targets must be covered by the artifact digest paths."""

    def test_fixture_executables_included_in_artifact_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            exe_a = bin_dir / "alpha.exe"
            exe_a.write_bytes(b"MZ-alpha")
            exe_f = bin_dir / "fixture.exe"
            exe_f.write_bytes(b"MZ-fixture")
            fake = _write_fake_ctest(
                root,
                ["alpha", "fixture_setup"],
                junit_cases=("alpha", "fixture_setup"),
                commands={"alpha": str(exe_a), "fixture_setup": str(exe_f)},
            )
            manifest = _ctest_manifest(selector="alpha")
            adapter = CTestAdapter(ctest_executable=str(fake))
            result = adapter.execute(manifest.tests[0], True, _ctx(root), 30.0)
            self.assertEqual(result.status, TestStatus.PASS, result.reason)
            paths = set(result.artifact_paths)
            self.assertIn(str(exe_a.resolve()), paths)
            self.assertIn(
                str(exe_f.resolve()),
                paths,
                "fixture executable missing from artifact provenance",
            )


if __name__ == "__main__":
    unittest.main()
