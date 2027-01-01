"""Tests for fail-closed policy evaluation and integrity verification."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.adapt.planner import build_plan
from testtube.constants import SCHEMA_VERSION, GateState, TestStatus
from testtube.contracts import parse_manifest, parse_policy
from testtube.verify.evaluator import evaluate_run


def _manifest_two_tests():
    return parse_manifest(
        {
            "schema_version": 1,
            "project": "eval-test",
            "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
            "tests": [
                {
                    "id": "T-1",
                    "contracts": ["C.1"],
                    "adapter": "command",
                    "command": ["${PYTHON}", "-c", "pass"],
                    "tier": "pr",
                },
                {
                    "id": "T-2",
                    "contracts": ["C.1"],
                    "adapter": "command",
                    "command": ["${PYTHON}", "-c", "pass"],
                    "tier": "pr",
                },
            ],
        }
    )


def _make_plan(manifest, tier: str = "pr", policy=None):
    return build_plan(
        manifest,
        tier=tier,
        baseline_sha="base1111",
        candidate_sha="cand2222",
        policy=policy,
    )


def _make_results(plan, statuses: dict[str, str], tree_dirty: bool = False, snapshot_changed: bool = False):
    exit_codes = {"PASS": 0, "FAIL": 1, "CRASH": 1, "TIMEOUT": None, "SKIPPED": None}
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": "test-run",
        "plan_hash": plan.plan_hash,
        "manifest_hash": plan.manifest_hash,
        "candidate_sha": plan.candidate_sha,
        "snapshot_changed": snapshot_changed,
        "pre_env": {
            "tree_dirty": tree_dirty, "is_git_repo": True, "head_sha": plan.candidate_sha, "git_status_ok": True
        },
        "post_env": {"tree_dirty": tree_dirty, "git_status_ok": True},
        "runner_errors": [],
        "results": [
            {
                "test_id": tid,
                "contracts": ["C.1"],
                "required": True,
                "status": status,
                "exit_code": exit_codes.get(status),
                "executed_cases": 0 if status == "SKIPPED" else 1,
                "passed_cases": 1 if status == "PASS" else 0,
                "failed_cases": 1 if status in {"FAIL", "CRASH", "TIMEOUT"} else 0,
                "skipped_cases": 1 if status == "SKIPPED" else 0,
                "duration_seconds": 0.01,
                "reason": status,
            }
            for tid, status in statuses.items()
        ],
    }


class TestEvaluatorPrecedence(unittest.TestCase):
    def test_all_pass_clean_tree_is_release_eligible(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(manifest, tier="pr", policy=policy)
        receipt = evaluate_run(plan, _make_results(plan, {"T-1": "PASS", "T-2": "PASS"}), policy)
        self.assertEqual(receipt.gate, GateState.PASS)
        self.assertTrue(receipt.release_eligible)

    def test_clean_tree_policy_requires_git_status_from_both_snapshots(self) -> None:
        manifest = _manifest_two_tests()
        for policy_flag in ("require_clean_tree", "require_release_eligible"):
            policy = parse_policy({"schema_version": 1, "name": "clean", policy_flag: True})
            plan = _make_plan(manifest, tier="pr", policy=policy)
            for snapshot_key in ("pre_env", "post_env"):
                with self.subTest(policy_flag=policy_flag, snapshot_key=snapshot_key):
                    raw = _make_results(plan, {"T-1": "PASS", "T-2": "PASS"})
                    self.assertTrue(evaluate_run(plan, raw, policy).release_eligible)
                    raw[snapshot_key]["git_status_ok"] = False
                    receipt = evaluate_run(plan, raw, policy)
                    self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
                    self.assertFalse(receipt.release_eligible)
                    self.assertTrue(any("git status" in error for error in receipt.integrity_errors))

    def test_legacy_results_can_pass_pr_without_release_eligibility(self) -> None:
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(_manifest_two_tests(), tier="pr", policy=policy)
        raw = _make_results(plan, {"T-1": "PASS", "T-2": "PASS"})
        for snapshot_key in ("pre_env", "post_env"):
            del raw[snapshot_key]["git_status_ok"]
        receipt = evaluate_run(plan, raw, policy)
        self.assertEqual(receipt.gate, GateState.PASS)
        self.assertFalse(receipt.release_eligible)

    def test_fail_beats_inconclusive(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(manifest, tier="pr", policy=policy)
        receipt = evaluate_run(plan, _make_results(plan, {"T-1": "FAIL", "T-2": "SKIPPED"}), policy)
        self.assertEqual(receipt.gate, GateState.FAIL)
        self.assertFalse(receipt.release_eligible)

    def test_missing_capability_skip_is_inconclusive(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(manifest, tier="pr", policy=policy)
        receipt = evaluate_run(plan, _make_results(plan, {"T-1": "PASS", "T-2": "SKIPPED"}), policy)
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertFalse(receipt.release_eligible)

    def test_tampered_plan_hash_is_inconclusive(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(manifest, tier="pr", policy=policy)
        raw = _make_results(plan, {"T-1": "PASS", "T-2": "PASS"})
        raw["plan_hash"] = "deadbeef"
        receipt = evaluate_run(plan, raw, policy)
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(receipt.integrity_errors)

    def test_duplicate_result_ids_fail_closed(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(manifest, tier="pr", policy=policy)
        raw = _make_results(plan, {"T-1": "PASS", "T-2": "PASS"})
        raw["results"].append(dict(raw["results"][0]))
        receipt = evaluate_run(plan, raw, policy)
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("Duplicate" in err for err in receipt.integrity_errors))

    def test_missing_required_result_fails_closed(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "pr"})
        plan = _make_plan(manifest, tier="pr", policy=policy)
        raw = _make_results(plan, {"T-1": "PASS"})
        receipt = evaluate_run(plan, raw, policy)
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("Missing result" in err for err in receipt.integrity_errors))

    def test_zero_required_tests_fails_closed(self) -> None:
        manifest = _manifest_two_tests()
        policy = parse_policy({"schema_version": 1, "name": "smoke"})
        plan = _make_plan(manifest, tier="smoke", policy=policy)
        raw = _make_results(plan, {})
        receipt = evaluate_run(plan, raw, policy)
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertTrue(any("zero" in err.lower() for err in receipt.integrity_errors))

    def test_known_failure_is_never_clean_pass(self) -> None:
        manifest = _manifest_two_tests()
        dev_policy = parse_policy(
            {
                "schema_version": 1,
                "name": "dev",
                "allow_known_failures": True,
                "known_failures": [
                    {"test_id": "T-2", "issue": "FF-999", "expires": "2027-12-31"}
                ],
            }
        )
        plan = _make_plan(manifest, tier="pr", policy=dev_policy)
        receipt = evaluate_run(
            plan,
            _make_results(plan, {"T-1": "PASS", "T-2": "FAIL"}),
            dev_policy,
            today=date(2027, 1, 1),
        )
        self.assertEqual(receipt.gate, GateState.DEV_EXCEPTION)
        self.assertFalse(receipt.release_eligible)
        self.assertEqual(receipt.known_failures[0]["raw_status"], TestStatus.FAIL.value)

        expired = evaluate_run(
            plan,
            _make_results(plan, {"T-1": "PASS", "T-2": "FAIL"}),
            dev_policy,
            today=date(2028, 1, 1),
        )
        self.assertEqual(expired.gate, GateState.FAIL)

    def test_dirty_tree_blocks_release_policy(self) -> None:
        manifest = _manifest_two_tests()
        release_policy = parse_policy(
            {
                "schema_version": 1,
                "name": "release",
                "require_clean_tree": True,
                "require_release_eligible": True,
            }
        )
        plan = _make_plan(manifest, tier="pr", policy=release_policy)
        receipt = evaluate_run(
            plan,
            _make_results(plan, {"T-1": "PASS", "T-2": "PASS"}, tree_dirty=True),
            release_policy,
        )
        self.assertEqual(receipt.gate, GateState.INCONCLUSIVE)
        self.assertFalse(receipt.release_eligible)


if __name__ == "__main__":
    unittest.main()
