"""Change-aware Adapt (v0.2) tests against real disposable git repositories."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.adapt.git_diff import collect_git_diff
from testtube.adapt.planner import build_plan, explain_test
from testtube.cli import main as cli_main
from testtube.contracts import load_manifest, load_policy, parse_plan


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


def _write_manifest(
    root: Path,
    tests: list[dict],
    contracts: list[dict] | None = None,
    extra: dict | None = None,
    name: str = "testtube.manifest.json",
) -> Path:
    if contracts is None:
        contract_ids = []
        for test in tests:
            for contract_id in test.get("contracts", []):
                if contract_id not in contract_ids:
                    contract_ids.append(contract_id)
        contracts = [
            {"id": contract_id, "owner": "docs/spec.md", "intent": "Test contract."}
            for contract_id in contract_ids
        ] or [{"id": "C.1", "owner": "docs/spec.md", "intent": "Test contract."}]
    payload = {
        "schema_version": 1,
        "project": "impact-test",
        "contracts": contracts,
        "tests": tests,
    }
    if extra:
        payload.update(extra)
    path = root / name
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _write_policy(root: Path, name: str = "testtube.policy.json", **overrides) -> Path:
    payload = {
        "schema_version": 1,
        "name": "impact-policy",
        "tier": "pr",
        "required_tiers": [],
        "required_tags": [],
    }
    payload.update(overrides)
    path = root / name
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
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


def _commit_all(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-m", message)
    return _git(root, "rev-parse", "HEAD")


class TestTargetedImpact(unittest.TestCase):
    def test_targeted_change_selects_mapped_and_mandatory_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-B", ["C.B"], ["src/b.py"]),
                _command_test("T-A", ["C.A"], ["src/a.py"]),
                _command_test("T-SMOKE", ["C.S"], ["src/smoke.py"], tier="nightly", tags=["smoke"]),
                _command_test("T-CRITICAL", ["C.CR"], ["src/critical.py"], tier="release", tags=["critical"]),
                _command_test(
                    "T-POLICY",
                    ["C.P"],
                    ["src/policy.py"],
                    tier="release",
                    tags=["policy-tag"],
                ),
                _command_test("T-OFF", ["C.A"], ["src/a.py"], enabled=False),
            ]
            manifest_path = _write_manifest(root, tests)
            policy_path = _write_policy(root, required_tags=["policy-tag"])
            for rel in ("src/a.py", "src/b.py", "src/smoke.py", "src/critical.py", "src/policy.py"):
                _write_file(root, rel, "value = 1\n")
            base_sha = _commit_all(root, "base")

            _write_file(root, "src/a.py", "value = 2\n")
            head_sha = _commit_all(root, "change a")

            manifest = load_manifest(manifest_path)
            policy = load_policy(policy_path)
            plan = build_plan(
                manifest,
                tier="pr",
                policy=policy,
                baseline_sha=base_sha,
                candidate_sha=head_sha,
                project_root=root,
                base=base_sha,
                head="HEAD",
                manifest_path=manifest_path,
                policy_path=policy_path,
            )

            self.assertEqual(plan.fallback_reason, "")
            self.assertEqual(plan.baseline_sha, base_sha)
            self.assertEqual(plan.candidate_sha, head_sha)
            selected_ids = [item.test.id for item in plan.selected]
            self.assertEqual(selected_ids, ["T-A", "T-SMOKE", "T-CRITICAL", "T-POLICY"])
            excluded_ids = [item.test_id for item in plan.excluded]
            self.assertEqual(excluded_ids, ["T-B", "T-OFF"])

            by_id = {item.test.id: item for item in plan.selected}
            self.assertEqual(by_id["T-A"].matched_changed_files, ("src/a.py",))
            self.assertIn("src/a.py", by_id["T-A"].selection_reason)
            self.assertTrue(by_id["T-SMOKE"].required)
            self.assertIn("smoke", by_id["T-SMOKE"].selection_reason)
            self.assertTrue(by_id["T-CRITICAL"].required)
            self.assertIn("critical", by_id["T-CRITICAL"].selection_reason)
            self.assertTrue(by_id["T-POLICY"].required)
            self.assertIn("policy required tag", by_id["T-POLICY"].selection_reason)

            excluded_by_id = {item.test_id: item for item in plan.excluded}
            self.assertIn("src/a.py", excluded_by_id["T-B"].reason)
            self.assertIn("disabled", excluded_by_id["T-OFF"].reason)

            self.assertEqual(plan.impact_summary["changed_files"], ["src/a.py"])
            self.assertEqual(plan.impact_summary["fallback_reason"], "")
            self.assertIn("git diff --name-status -M", plan.impact_summary["comparison_method"])
            self.assertEqual(plan.impact_summary["base_sha"], base_sha)
            self.assertEqual(plan.impact_summary["head_sha"], head_sha)

            roundtrip = parse_plan(json.loads(json.dumps(plan.to_dict())))
            self.assertEqual(roundtrip.plan_hash, plan.plan_hash)

            selected_explain = explain_test(plan, "T-A")
            self.assertIsNotNone(selected_explain)
            assert selected_explain is not None
            self.assertEqual(selected_explain["matched_changed_files"], ["src/a.py"])
            self.assertEqual(selected_explain["changed_files"], ["src/a.py"])
            excluded_explain = explain_test(plan, "T-B")
            self.assertIsNotNone(excluded_explain)
            assert excluded_explain is not None
            self.assertEqual(excluded_explain["decision"], "excluded")
            self.assertIn("src/a.py", str(excluded_explain["exclusion_reason"]))

    def test_mandatory_policy_tier_is_retained_even_when_unaffected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-A", ["C.A"], ["src/a.py"], tier="pr"),
                _command_test("T-DOC", ["C.D"], ["src/d.py"], tier="doc", required=False),
            ]
            manifest_path = _write_manifest(root, tests)
            policy_path = _write_policy(root, required_tiers=["pr"])
            _write_file(root, "src/a.py", "value = 1\n")
            _write_file(root, "src/d.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "src/a.py", "value = 2\n")
            _commit_all(root, "change a")

            manifest = load_manifest(manifest_path)
            policy = load_policy(policy_path)
            plan = build_plan(
                manifest,
                tier="pr",
                policy=policy,
                project_root=root,
                base=base_sha,
                head="HEAD",
                manifest_path=manifest_path,
                policy_path=policy_path,
            )
            selected_ids = [item.test.id for item in plan.selected]
            self.assertIn("T-A", selected_ids)
            self.assertTrue(all(item.required for item in plan.selected if item.test.id == "T-A"))
            self.assertIn("T-DOC", [item.test_id for item in plan.excluded])


class TestRenameDeletionAndWorkingTree(unittest.TestCase):
    def test_rename_and_deletion_map_both_old_and_new_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-OLD", ["C.1"], ["src/old.py"]),
                _command_test("T-NEW", ["C.1"], ["src/new.py"]),
                _command_test("T-DEL", ["C.1"], ["src/gone.py"]),
            ]
            manifest_path = _write_manifest(root, tests)
            _write_file(root, "src/old.py", "old_impl = 'rename_me' * 20\n")
            _write_file(root, "src/gone.py", "deleted_impl = 'remove_me' * 10\n")
            base_sha = _commit_all(root, "base")

            _git(root, "mv", "src/old.py", "src/new.py")
            (root / "src" / "gone.py").unlink()
            head_sha = _commit_all(root, "rename and delete")

            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertEqual(plan.fallback_reason, "")
            self.assertEqual(
                plan.impact_summary["changed_files"],
                ["src/gone.py", "src/new.py", "src/old.py"],
            )
            changes = plan.impact_summary["changes"]
            renamed = [c for c in changes if c["status"] == "renamed"]
            self.assertEqual(len(renamed), 1)
            self.assertEqual(renamed[0]["path"], "src/new.py")
            self.assertEqual(renamed[0]["old_path"], "src/old.py")
            deleted = [c for c in changes if c["status"] == "deleted"]
            self.assertEqual([c["path"] for c in deleted], ["src/gone.py"])

            selected_ids = sorted(item.test.id for item in plan.selected)
            self.assertEqual(selected_ids, ["T-DEL", "T-NEW", "T-OLD"])
            by_id = {item.test.id: item for item in plan.selected}
            self.assertIn("src/old.py", by_id["T-OLD"].selection_reason)
            self.assertIn("src/new.py", by_id["T-NEW"].selection_reason)
            self.assertIn("src/gone.py", by_id["T-DEL"].selection_reason)

    def test_dirty_and_untracked_changes_are_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-A", ["C.1"], ["src/a.py"]),
                _command_test("T-B", ["C.1"], ["src/b.py"]),
            ]
            manifest_path = _write_manifest(root, tests)
            _write_file(root, "src/a.py", "value = 1\n")
            _commit_all(root, "base")

            _write_file(root, "src/a.py", "value = 2\n")
            _write_file(root, "src/b.py", "value = 1\n")

            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base="HEAD",
                head="HEAD",
                manifest_path=manifest_path,
            )
            self.assertEqual(plan.fallback_reason, "")
            self.assertEqual(plan.impact_summary["changed_files"], ["src/a.py", "src/b.py"])
            self.assertEqual(
                sorted(item.test.id for item in plan.selected), ["T-A", "T-B"]
            )
            sources = {c["path"]: (c["status"], c["source"]) for c in plan.impact_summary["changes"]}
            self.assertEqual(sources["src/a.py"], ("modified", "working_tree"))
            self.assertEqual(sources["src/b.py"], ("untracked", "untracked"))


class TestGitDiffDetails(unittest.TestCase):
    def test_default_refs_resolve_and_record_comparison_method(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            _write_file(root, "src/a.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "src/a.py", "value = 2\n")
            head_sha = _commit_all(root, "change")

            default_result = collect_git_diff(root)
            self.assertTrue(default_result.ok)
            self.assertEqual(default_result.base_ref, "HEAD")
            self.assertEqual(default_result.head_ref, "HEAD")
            self.assertEqual(default_result.base_sha, head_sha)
            self.assertEqual(default_result.head_sha, head_sha)
            self.assertIn("git diff --name-status -M", default_result.comparison_method)
            self.assertIn("git status --porcelain", default_result.comparison_method)
            self.assertEqual(default_result.changes, ())

            diff = collect_git_diff(root, base=base_sha, head=head_sha)
            self.assertEqual(diff.base_sha, base_sha)
            self.assertEqual(diff.head_sha, head_sha)
            self.assertEqual(diff.changed_files, ("src/a.py",))


class TestFallbackTriggers(unittest.TestCase):
    def _base_repo(self, tmp: str, tests: list[dict], extra: dict | None = None):
        root = Path(tmp) / "repo"
        _init_repo(root)
        manifest_path = _write_manifest(root, tests, extra=extra)
        _write_file(root, "src/a.py", "value = 1\n")
        _write_file(root, "src/b.py", "value = 1\n")
        base_sha = _commit_all(root, "base")
        return root, manifest_path, base_sha

    def test_unmapped_file_change_triggers_full_suite_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, base_sha = self._base_repo(
                tmp,
                [
                    _command_test("T-A", ["C.1"], ["src/a.py"]),
                    _command_test("T-OFF", ["C.1"], ["src/a.py"], enabled=False),
                ],
            )
            _write_file(root, "src/unmapped.py", "value = 1\n")
            head_sha = _commit_all(root, "unmapped source")

            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertIn("unmapped", plan.fallback_reason)
            self.assertIn("src/unmapped.py", plan.fallback_reason)
            self.assertEqual(plan.impact_summary["fallback_reason"], plan.fallback_reason)
            self.assertEqual(plan.impact_summary["unmapped_files"], ["src/unmapped.py"])
            self.assertEqual([item.test.id for item in plan.selected], ["T-A"])
            self.assertIn("full-suite fallback", plan.selected[0].selection_reason)
            self.assertEqual([item.test_id for item in plan.excluded], ["T-OFF"])

    def test_global_build_and_config_file_changes_trigger_fallback(self) -> None:
        for changed_path in ("CMakeLists.txt", "pyproject.toml", ".github/workflows/ci.yml"):
            with self.subTest(changed_path=changed_path), tempfile.TemporaryDirectory() as tmp:
                root, manifest_path, base_sha = self._base_repo(
                    tmp, [_command_test("T-A", ["C.1"], ["src/a.py"])]
                )
                _write_file(root, changed_path, "content\n")
                head_sha = _commit_all(root, f"change {changed_path}")

                manifest = load_manifest(manifest_path)
                plan = build_plan(
                    manifest,
                    tier="pr",
                    project_root=root,
                    base=base_sha,
                    head=head_sha,
                    manifest_path=manifest_path,
                )
                self.assertIn("global build/config file changed", plan.fallback_reason)
                self.assertIn(changed_path, plan.fallback_reason)
                self.assertEqual([item.test.id for item in plan.selected], ["T-A"])

    def test_configurable_manifest_fallback_globs_and_prefixes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, base_sha = self._base_repo(
                tmp,
                [_command_test("T-A", ["C.1"], ["src/a.py"])],
                extra={
                    "impact": {
                        "fallback_globs": ["config/*.ini"],
                        "fallback_prefixes": ["schema/"],
                    }
                },
            )
            _write_file(root, "config/settings.ini", "x = 1\n")
            head_sha = _commit_all(root, "change config ini")
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertIn("config/settings.ini", plan.fallback_reason)

        with tempfile.TemporaryDirectory() as tmp:
            root, manifest_path, base_sha = self._base_repo(
                tmp,
                [_command_test("T-A", ["C.1"], ["src/a.py"])],
                extra={"fallback_prefixes": ["schema/"]},
            )
            _write_file(root, "schema/model.json", "{}\n")
            head_sha = _commit_all(root, "change schema")
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertIn("schema/model.json", plan.fallback_reason)

    def test_manifest_change_deleted_and_disabled_tests_trigger_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-1", ["C.1"], ["src/a.py"]),
                _command_test("T-2", ["C.1"], ["src/b.py"]),
            ]
            manifest_path = _write_manifest(root, tests)
            _write_file(root, "src/a.py", "value = 1\n")
            _write_file(root, "src/b.py", "value = 1\n")
            base_sha = _commit_all(root, "base")

            _write_manifest(root, [tests[0]])
            head_sha = _commit_all(root, "delete T-2")
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertIn("deleted", plan.fallback_reason)
            self.assertIn("T-2", plan.fallback_reason)
            self.assertEqual(plan.impact_summary["deleted_tests"], ["T-2"])
            self.assertIn("full-suite fallback", plan.selected[0].selection_reason)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-1", ["C.1"], ["src/a.py"]),
                _command_test("T-2", ["C.1"], ["src/b.py"]),
            ]
            manifest_path = _write_manifest(root, tests)
            _write_file(root, "src/a.py", "value = 1\n")
            _write_file(root, "src/b.py", "value = 1\n")
            base_sha = _commit_all(root, "base")

            disabled_tests = [tests[0], {**tests[1], "enabled": False}]
            _write_manifest(root, disabled_tests)
            head_sha = _commit_all(root, "disable T-2")
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertIn("disabled", plan.fallback_reason)
            self.assertIn("T-2", plan.fallback_reason)
            self.assertEqual(plan.impact_summary["disabled_tests"], ["T-2"])
            self.assertEqual([item.test_id for item in plan.excluded], ["T-2"])

    def test_manifest_and_policy_file_changes_trigger_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [_command_test("T-1", ["C.1"], ["src/a.py"])]
            manifest_path = _write_manifest(root, tests)
            policy_path = _write_policy(root)
            _write_file(root, "src/a.py", "value = 1\n")
            base_sha = _commit_all(root, "base")

            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            payload["contracts"][0]["intent"] = "Updated contract intent."
            manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            head_sha = _commit_all(root, "edit manifest")
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
                policy_path=policy_path,
            )
            self.assertIn("manifest file changed", plan.fallback_reason)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [_command_test("T-1", ["C.1"], ["src/a.py"])]
            manifest_path = _write_manifest(root, tests)
            policy_path = _write_policy(root)
            _write_file(root, "src/a.py", "value = 1\n")
            base_sha = _commit_all(root, "base")

            _write_policy(root, global_budget_seconds=999)
            head_sha = _commit_all(root, "edit policy")
            manifest = load_manifest(manifest_path)
            policy = load_policy(policy_path)
            plan = build_plan(
                manifest,
                tier="pr",
                policy=policy,
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
                policy_path=policy_path,
            )
            self.assertIn("policy file changed", plan.fallback_reason)

    def test_unavailable_git_or_unresolvable_refs_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "not-a-repo"
            root.mkdir()
            tests = [_command_test("T-1", ["C.1"], ["src/a.py"])]
            manifest_path = _write_manifest(root, tests)
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base="HEAD~1",
                head="HEAD",
                manifest_path=manifest_path,
            )
            self.assertIn("git history unavailable", plan.fallback_reason)
            self.assertIn("not a git repository", plan.fallback_reason)
            self.assertEqual([item.test.id for item in plan.selected], ["T-1"])
            self.assertEqual(plan.impact_summary["fallback_reason"], plan.fallback_reason)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [_command_test("T-1", ["C.1"], ["src/a.py"])]
            manifest_path = _write_manifest(root, tests)
            _write_file(root, "src/a.py", "value = 1\n")
            _commit_all(root, "base")
            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base="no-such-ref",
                head="HEAD",
                manifest_path=manifest_path,
            )
            self.assertIn("git history unavailable", plan.fallback_reason)
            self.assertIn("cannot resolve", plan.fallback_reason)
            self.assertIn("no-such-ref", plan.fallback_reason)
            self.assertEqual([item.test.id for item in plan.selected], ["T-1"])


class TestCoverageGapsAndReports(unittest.TestCase):
    def test_affected_contract_with_zero_enabled_tests_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            contracts = [
                {"id": "C.COVERED", "owner": "src/a.py", "intent": "Covered."},
                {"id": "C.GAP", "owner": "src/a.py", "intent": "Uncovered."},
            ]
            tests = [
                _command_test("T-A", ["C.COVERED"], ["src/a.py"]),
                _command_test("T-OFF", ["C.GAP"], ["src/a.py"], enabled=False),
            ]
            manifest_path = _write_manifest(root, tests, contracts=contracts)
            _write_file(root, "src/a.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "src/a.py", "value = 2\n")
            head_sha = _commit_all(root, "change a")

            manifest = load_manifest(manifest_path)
            plan = build_plan(
                manifest,
                tier="pr",
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
            )
            self.assertEqual(plan.fallback_reason, "")
            self.assertEqual(plan.impact_summary["coverage_gaps"], ["C.GAP"])
            self.assertEqual(plan.impact_summary["affected_contracts"], ["C.COVERED", "C.GAP"])

    def test_plan_json_and_report_md_include_impact_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            contracts = [
                {"id": "C.COVERED", "owner": "src/a.py", "intent": "Covered."},
                {"id": "C.GAP", "owner": "src/a.py", "intent": "Uncovered."},
            ]
            tests = [_command_test("T-A", ["C.COVERED"], ["src/a.py"])]
            manifest_path = _write_manifest(root, tests, contracts=contracts)
            policy_path = _write_policy(root)
            _write_file(root, "src/a.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "src/a.py", "value = 2\n")
            head_sha = _commit_all(root, "change a")

            run_dir = Path(tmp) / "run"
            rc = cli_main(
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
            plan_json = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual(plan_json["impact_summary"]["changed_files"], ["src/a.py"])
            self.assertEqual(plan_json["impact_summary"]["coverage_gaps"], ["C.GAP"])
            self.assertEqual(plan_json["impact_summary"]["fallback_reason"], "")
            report_md = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("## Impact Summary", report_md)
            self.assertIn("src/a.py", report_md)
            self.assertIn("C.GAP", report_md)
            self.assertIn("Fallback reason", report_md)
            receipt_json = json.loads((run_dir / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt_json["impact_summary"]["changed_files"], ["src/a.py"])

    def test_report_md_shows_fallback_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [_command_test("T-A", ["C.COVERED"], ["src/a.py"])]
            manifest_path = _write_manifest(root, tests)
            policy_path = _write_policy(root)
            _write_file(root, "src/a.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "CMakeLists.txt", "project(x)\n")
            head_sha = _commit_all(root, "build change")

            run_dir = Path(tmp) / "run"
            rc = cli_main(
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
            report_md = (run_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("global build/config file changed: CMakeLists.txt", report_md)


class TestDeterminismAndExplain(unittest.TestCase):
    def test_repeated_runs_produce_identical_deterministic_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-Z", ["C.Z"], ["src/z.py"], tier="pr"),
                _command_test("T-A", ["C.A"], ["src/a.py"], tier="pr"),
                _command_test("T-SMOKE", ["C.S"], ["src/s.py"], tier="nightly", tags=["smoke"]),
            ]
            manifest_path = _write_manifest(root, tests)
            _write_file(root, "src/a.py", "value = 1\n")
            _write_file(root, "src/z.py", "value = 1\n")
            _write_file(root, "src/s.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "src/a.py", "value = 2\n")
            head_sha = _commit_all(root, "change a")

            manifest = load_manifest(manifest_path)
            plans = [
                build_plan(
                    manifest,
                    tier="pr",
                    project_root=root,
                    base=base_sha,
                    head=head_sha,
                    manifest_path=manifest_path,
                )
                for _ in range(2)
            ]
            first, second = plans
            self.assertEqual(
                [item.test.id for item in first.selected],
                [item.test.id for item in second.selected],
            )
            self.assertEqual(
                [item.test.id for item in first.selected], ["T-A", "T-SMOKE"]
            )
            self.assertEqual(first.fallback_reason, second.fallback_reason)
            self.assertEqual(first.impact_summary, second.impact_summary)
            self.assertEqual(
                [item.selection_reason for item in first.selected],
                [item.selection_reason for item in second.selected],
            )
            payload_a = first.payload_without_hash()
            payload_b = second.payload_without_hash()
            payload_a.pop("created_at", None)
            payload_b.pop("created_at", None)
            self.assertEqual(payload_a, payload_b)

    def test_explain_shows_fallback_reason_and_policy_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _init_repo(root)
            tests = [
                _command_test("T-A", ["C.A"], ["src/a.py"]),
                _command_test("T-POLICY", ["C.P"], ["src/p.py"], tier="release", tags=["policy-tag"]),
            ]
            manifest_path = _write_manifest(root, tests)
            policy_path = _write_policy(root, required_tags=["policy-tag"])
            _write_file(root, "src/a.py", "value = 1\n")
            _write_file(root, "src/p.py", "value = 1\n")
            base_sha = _commit_all(root, "base")
            _write_file(root, "src/a.py", "value = 2\n")
            head_sha = _commit_all(root, "change a")

            manifest = load_manifest(manifest_path)
            policy = load_policy(policy_path)
            plan = build_plan(
                manifest,
                tier="pr",
                policy=policy,
                project_root=root,
                base=base_sha,
                head=head_sha,
                manifest_path=manifest_path,
                policy_path=policy_path,
            )
            explained = explain_test(plan, "T-POLICY")
            self.assertIsNotNone(explained)
            assert explained is not None
            self.assertEqual(explained["decision"], "selected")
            self.assertIn("policy required tag", str(explained["selection_reason"]))


if __name__ == "__main__":
    unittest.main()
