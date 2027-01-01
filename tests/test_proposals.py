"""Tests for v0.3 advisory coverage proposals (unit, CLI, report, schema)."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.adapt.planner import build_plan
from testtube.adapt.proposals import ProposalReport, generate_proposals, proposals_from_plan
from testtube.cli import main as cli_main
from testtube.contracts import canonical_sha256, load_manifest, parse_manifest, parse_plan, parse_policy


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({completed.returncode}): "
            f"{completed.stdout}\n{completed.stderr}"
        )
    return completed.stdout.strip()


def _init_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init")
    _git(root, "config", "user.email", "testtube@example.invalid")
    _git(root, "config", "user.name", "TestTube Test")
    _git(root, "config", "commit.gpgsign", "false")


def _write_file(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _commit_all(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _write_manifest(root: Path, tests: list[dict], contracts: list[dict]) -> Path:
    payload = {
        "schema_version": 1,
        "project": "proposal-test",
        "contracts": contracts,
        "tests": tests,
    }
    path = root / "testtube.manifest.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _write_policy(root: Path) -> Path:
    path = root / "testtube.policy.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "proposal-policy",
                "tier": "pr",
                "required_tiers": [],
                "required_tags": [],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _command_test(test_id: str, contracts: list[str], paths: list[str], **overrides) -> dict:
    test = {
        "id": test_id,
        "contracts": contracts,
        "adapter": "command",
        "command": ["${PYTHON}", "-c", "pass"],
        "tier": "pr",
        "paths": paths,
    }
    test.update(overrides)
    return test


def _sample_contracts() -> list[dict]:
    return [
        {"id": "C.COVERED", "owner": "src/a.py", "intent": "Covered contract."},
        {"id": "C.GAP", "owner": "src/gap.py", "intent": "Uncovered gap contract."},
    ]


def _sample_tests() -> list[dict]:
    return [
        _command_test("T-A", ["C.COVERED"], ["src/a.py"]),
        _command_test("T-OFF", ["C.GAP"], ["src/legacy.py"], enabled=False),
    ]


def _run_cli(argv: list[str]) -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        rc = cli_main(argv)
    return rc, buffer.getvalue()


def _repo_fixture(tmp: str):
    root = Path(tmp) / "repo"
    _init_repo(root)
    manifest_path = _write_manifest(root, _sample_tests(), _sample_contracts())
    policy_path = _write_policy(root)
    _write_file(root, "src/a.py", "value = 1\n")
    _write_file(root, "src/gap.py", "gap = 1\n")
    _write_file(root, "src/legacy.py", "legacy = 1\n")
    base_sha = _commit_all(root, "base")
    _write_file(root, "src/unmapped.py", "new_file = 1\n")
    head_sha = _commit_all(root, "add unmapped file")
    return root, manifest_path, policy_path, base_sha, head_sha


class TestProposalGeneration(unittest.TestCase):
    def test_coverage_gap_and_unmapped_change_are_structured_and_deterministic(self) -> None:
        manifest = parse_manifest(
            {
                "schema_version": 1,
                "project": "proposal-unit",
                "contracts": _sample_contracts(),
                "tests": _sample_tests(),
            }
        )
        impact_summary = {
            "coverage_gaps": ["C.GAP"],
            "unmapped_files": ["src/unmapped.py"],
        }
        report = generate_proposals(manifest, impact_summary)
        self.assertIsInstance(report, ProposalReport)
        self.assertTrue(report.advisory_only)
        payload = report.to_dict()
        self.assertEqual(payload["schema_version"], 1)
        self.assertTrue(payload["advisory_only"])
        self.assertEqual(payload["coverage_gaps"], ["C.GAP"])
        self.assertEqual(payload["unmapped_files"], ["src/unmapped.py"])
        self.assertEqual(payload["proposal_count"], 2)
        self.assertEqual([p["kind"] for p in payload["proposals"]], ["coverage_gap", "unmapped_change"])

        coverage = payload["proposals"][0]
        self.assertTrue(coverage["advisory_only"])
        self.assertEqual(coverage["contracts"], ["C.GAP"])
        self.assertIn("src/gap.py", coverage["target_paths"])
        self.assertIn("src/legacy.py", coverage["target_paths"])
        self.assertTrue(coverage["suggested_test_id"].startswith("PROP-COVERAGE-"))
        self.assertIn("C.GAP", coverage["rationale"])
        self.assertGreaterEqual(coverage["confidence"], 0.0)
        self.assertLessEqual(coverage["confidence"], 1.0)

        unmapped = payload["proposals"][1]
        self.assertTrue(unmapped["advisory_only"])
        self.assertEqual(unmapped["target_paths"], ["src/unmapped.py"])
        self.assertTrue(unmapped["suggested_test_id"].startswith("PROP-UNMAPPED-"))
        self.assertIn("src/unmapped.py", unmapped["rationale"])
        self.assertGreaterEqual(unmapped["confidence"], 0.0)
        self.assertLessEqual(unmapped["confidence"], 1.0)

        repeated = generate_proposals(manifest, impact_summary).to_dict()
        self.assertEqual(payload, repeated)
        self.assertEqual(
            canonical_sha256(payload),
            canonical_sha256(repeated),
        )

    def test_manifest_only_generation_finds_coverage_gaps_without_mutating_manifest(self) -> None:
        manifest = parse_manifest(
            {
                "schema_version": 1,
                "project": "proposal-unit",
                "contracts": _sample_contracts(),
                "tests": [_command_test("T-A", ["C.COVERED"], ["src/a.py"])],
            }
        )
        before = manifest.to_dict()
        before_hash = manifest.manifest_hash
        report = generate_proposals(manifest)
        self.assertEqual(manifest.to_dict(), before)
        self.assertEqual(manifest.manifest_hash, before_hash)
        self.assertEqual(report.coverage_gaps, ("C.GAP",))
        self.assertEqual(len(report.proposals), 1)
        self.assertEqual(report.proposals[0].kind, "coverage_gap")
        self.assertTrue(report.proposals[0].advisory_only)

    def test_proposals_from_plan_uses_impact_summary(self) -> None:
        manifest = parse_manifest(
            {
                "schema_version": 1,
                "project": "proposal-unit",
                "contracts": _sample_contracts(),
                "tests": _sample_tests(),
            }
        )
        plan = build_plan(manifest, tier="pr")
        # A frozen plan has no impact summary; proposals still work from manifest coverage gaps.
        report = proposals_from_plan(plan, manifest=manifest)
        self.assertTrue(report.advisory_only)
        self.assertEqual(report.plan_hash, plan.plan_hash)
        self.assertEqual(report.coverage_gaps, ("C.GAP",))

    def test_schema_file_matches_payload_shape(self) -> None:
        schema = json.loads((ROOT / "schemas" / "proposals.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertEqual(schema["properties"]["advisory_only"]["const"], True)
        required = set(schema["properties"]["proposals"]["items"]["required"])
        for field in (
            "proposal_id",
            "suggested_test_id",
            "target_paths",
            "rationale",
            "confidence",
            "advisory_only",
        ):
            self.assertIn(field, required)


class TestProposeCli(unittest.TestCase):
    def test_propose_command_writes_structured_advisory_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, policy_path, base_sha, head_sha = _repo_fixture(tmp)
            manifest_before = manifest_path.read_bytes()
            policy_before = policy_path.read_bytes()
            proposals_path = Path(tmp) / "proposals.json"

            rc, stdout = _run_cli(
                [
                    "propose",
                    "--project",
                    str(root),
                    "--manifest",
                    str(manifest_path),
                    "--policy",
                    str(policy_path),
                    "--base",
                    base_sha,
                    "--head",
                    head_sha,
                    "--out",
                    str(proposals_path),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(proposals_path.read_text(encoding="utf-8"))
            self.assertTrue(payload["advisory_only"])
            self.assertEqual(payload["schema_version"], 1)
            self.assertIn("C.GAP", payload["coverage_gaps"])
            self.assertEqual(payload["unmapped_files"], ["src/unmapped.py"])
            kinds = {item["kind"] for item in payload["proposals"]}
            self.assertEqual(kinds, {"coverage_gap", "unmapped_change"})
            for item in payload["proposals"]:
                self.assertTrue(item["advisory_only"])
                self.assertIn("suggested_test_id", item)
                self.assertIn("target_paths", item)
                self.assertIn("rationale", item)
                self.assertIn("confidence", item)
            self.assertEqual(json.loads(stdout), payload)
            self.assertEqual(manifest_path.read_bytes(), manifest_before)
            self.assertEqual(policy_path.read_bytes(), policy_before)

    def test_propose_from_frozen_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, policy_path, base_sha, head_sha = _repo_fixture(tmp)
            plan_path = Path(tmp) / "plan.json"
            rc, _ = _run_cli(
                [
                    "plan",
                    "--project",
                    str(root),
                    "--manifest",
                    str(manifest_path),
                    "--policy",
                    str(policy_path),
                    "--base",
                    base_sha,
                    "--head",
                    head_sha,
                    "--out",
                    str(plan_path),
                ]
            )
            self.assertEqual(rc, 0)
            proposals_path = Path(tmp) / "proposals-from-plan.json"
            rc, stdout = _run_cli(
                [
                    "propose",
                    "--project",
                    str(root),
                    "--manifest",
                    str(manifest_path),
                    "--plan",
                    str(plan_path),
                    "--out",
                    str(proposals_path),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(proposals_path.read_text(encoding="utf-8"))
            self.assertIn("C.GAP", payload["coverage_gaps"])
            self.assertEqual(payload["unmapped_files"], ["src/unmapped.py"])
            self.assertEqual(json.loads(stdout), payload)

    def test_propose_manifest_only_without_git_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plain"
            root.mkdir()
            manifest_path = _write_manifest(root, _sample_tests(), _sample_contracts())
            proposals_path = Path(tmp) / "proposals.json"
            rc, stdout = _run_cli(
                [
                    "propose",
                    "--project",
                    str(root),
                    "--manifest",
                    str(manifest_path),
                    "--out",
                    str(proposals_path),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(proposals_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["coverage_gaps"], ["C.GAP"])
            self.assertEqual(payload["unmapped_files"], [])
            self.assertEqual([p["kind"] for p in payload["proposals"]], ["coverage_gap"])
            self.assertEqual(json.loads(stdout), payload)

    def test_propose_requires_manifest_or_plan(self) -> None:
        rc, _ = _run_cli(["propose", "--project", str(ROOT)])
        self.assertEqual(rc, 3)


class TestPlanExplainProposeFlags(unittest.TestCase):
    def test_plan_propose_preserves_plan_hash_and_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, policy_path, base_sha, head_sha = _repo_fixture(tmp)
            manifest_before = manifest_path.read_bytes()
            policy_before = policy_path.read_bytes()
            plan_plain = Path(tmp) / "plan-plain.json"
            plan_proposed = Path(tmp) / "plan-proposed.json"
            proposals_out = Path(tmp) / "proposals.json"
            fixed_time = "2027-01-01T00:00:00Z"

            with mock.patch("testtube.adapt.planner.utc_now_iso", return_value=fixed_time):
                rc, _ = _run_cli(
                    [
                        "plan",
                        "--project",
                        str(root),
                        "--manifest",
                        str(manifest_path),
                        "--policy",
                        str(policy_path),
                        "--base",
                        base_sha,
                        "--head",
                        head_sha,
                        "--out",
                        str(plan_plain),
                    ]
                )
                self.assertEqual(rc, 0)
                rc, stdout = _run_cli(
                    [
                        "plan",
                        "--project",
                        str(root),
                        "--manifest",
                        str(manifest_path),
                        "--policy",
                        str(policy_path),
                        "--base",
                        base_sha,
                        "--head",
                        head_sha,
                        "--out",
                        str(plan_proposed),
                        "--propose",
                        "--proposals-out",
                        str(proposals_out),
                    ]
                )
                self.assertEqual(rc, 0)

            plain = json.loads(plan_plain.read_text(encoding="utf-8"))
            proposed = json.loads(plan_proposed.read_text(encoding="utf-8"))
            self.assertEqual(plain["plan_hash"], proposed["plan_hash"])
            self.assertEqual(plain["selected"], proposed["selected"])
            self.assertEqual(plain["excluded"], proposed["excluded"])
            self.assertEqual(plain["impact_summary"], proposed["impact_summary"])
            self.assertEqual(plain["fallback_reason"], proposed["fallback_reason"])
            self.assertNotIn("proposals", plain)
            self.assertTrue(proposed["proposals"]["advisory_only"])
            self.assertIn("C.GAP", proposed["proposals"]["coverage_gaps"])
            self.assertEqual(json.loads(proposals_out.read_text(encoding="utf-8")), proposed["proposals"])
            self.assertTrue(json.loads(stdout)["proposals"]["advisory_only"])

            parsed = parse_plan(proposed)
            self.assertEqual(canonical_sha256(parsed.payload_without_hash()), proposed["plan_hash"])
            self.assertNotIn("proposals", parsed.payload_without_hash())
            self.assertEqual(manifest_path.read_bytes(), manifest_before)
            self.assertEqual(policy_path.read_bytes(), policy_before)

    def test_explain_propose_adds_advisory_proposals_without_changing_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, policy_path, base_sha, head_sha = _repo_fixture(tmp)
            plan_path = Path(tmp) / "plan.json"
            rc, _ = _run_cli(
                [
                    "plan",
                    "--project",
                    str(root),
                    "--manifest",
                    str(manifest_path),
                    "--policy",
                    str(policy_path),
                    "--base",
                    base_sha,
                    "--head",
                    head_sha,
                    "--out",
                    str(plan_path),
                ]
            )
            self.assertEqual(rc, 0)

            rc, plain_stdout = _run_cli(
                ["explain", "--plan", str(plan_path), "--test", "T-A"]
            )
            self.assertEqual(rc, 0)
            rc, proposed_stdout = _run_cli(
                [
                    "explain",
                    "--plan",
                    str(plan_path),
                    "--test",
                    "T-A",
                    "--propose",
                    "--manifest",
                    str(manifest_path),
                ]
            )
            self.assertEqual(rc, 0)
            plain = json.loads(plain_stdout)
            proposed = json.loads(proposed_stdout)
            self.assertEqual(plain["decision"], proposed["decision"])
            self.assertEqual(plain["reason"], proposed["reason"])
            self.assertNotIn("proposals", plain)
            self.assertTrue(proposed["proposals"]["advisory_only"])
            self.assertIn("C.GAP", proposed["proposals"]["coverage_gaps"])
            self.assertEqual(proposed["proposals"]["schema_version"], 1)


class TestReportMarkdownProposals(unittest.TestCase):
    def test_check_and_verify_report_include_advisory_proposals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, policy_path, base_sha, head_sha = _repo_fixture(tmp)
            run_dir = Path(tmp) / "run"
            rc, _ = _run_cli(
                [
                    "check",
                    "--project",
                    str(root),
                    "--manifest",
                    str(manifest_path),
                    "--policy",
                    str(policy_path),
                    "--base",
                    base_sha,
                    "--head",
                    head_sha,
                    "--out",
                    str(run_dir),
                ]
            )
            self.assertEqual(rc, 0)
            receipt = json.loads((run_dir / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["gate"], "PASS")
            report_md = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("## Advisory Proposals (Non-Authoritative)", report_md)
            self.assertIn("advisory_only: `true`", report_md)
            self.assertIn("C.GAP", report_md)
            self.assertIn("src/unmapped.py", report_md)
            self.assertIn("suggested test:", report_md)

            plan_json = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
            self.assertNotIn("proposals", plan_json)
            parsed = parse_plan(plan_json)
            self.assertEqual(canonical_sha256(parsed.payload_without_hash()), plan_json["plan_hash"])

            rc, _ = _run_cli(
                [
                    "verify",
                    "--run",
                    str(run_dir),
                    "--policy",
                    str(policy_path),
                ]
            )
            self.assertEqual(rc, 0)
            verified_receipt = json.loads((run_dir / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(verified_receipt["gate"], "PASS")
            verified_report = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("## Advisory Proposals (Non-Authoritative)", verified_report)
            self.assertIn("C.GAP", verified_report)


if __name__ == "__main__":
    unittest.main()
