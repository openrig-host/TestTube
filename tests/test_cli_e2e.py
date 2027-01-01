"""End-to-end negative control tests against a disposable copy of examples/minimal."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.cli import main as cli_main
from testtube.constants import ExitCode


class TestCliEndToEnd(unittest.TestCase):
    def test_negative_control_pass_fail_restore_inconclusive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "minimal"
            shutil.copytree(ROOT / "examples" / "minimal", project)
            manifest = project / "testtube.manifest.json"
            pr_policy = project / "testtube.policy.json"
            rel_policy = project / "testtube.release.policy.json"
            calc = project / "src" / "calculator.py"
            original_calc = calc.read_text(encoding="utf-8")

            run_pass = Path(tmp) / "run-pass"
            rc = cli_main(
                [
                    "check",
                    "--project",
                    str(project),
                    "--manifest",
                    str(manifest),
                    "--policy",
                    str(pr_policy),
                    "--tier",
                    "pr",
                    "--out",
                    str(run_pass),
                ]
            )
            self.assertEqual(rc, int(ExitCode.PASS))
            receipt_pass = json.loads((run_pass / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt_pass["gate"], "PASS")
            self.assertTrue((run_pass / "junit.xml").is_file())
            self.assertTrue((run_pass / "report.md").is_file())

            calc.write_text(original_calc.replace("return a + b", "return a - b"), encoding="utf-8")
            run_fail = Path(tmp) / "run-fail"
            rc = cli_main(
                [
                    "check",
                    "--project",
                    str(project),
                    "--manifest",
                    str(manifest),
                    "--policy",
                    str(pr_policy),
                    "--tier",
                    "pr",
                    "--out",
                    str(run_fail),
                ]
            )
            self.assertEqual(rc, int(ExitCode.FAIL))
            receipt_fail = json.loads((run_fail / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt_fail["gate"], "FAIL")
            self.assertEqual(receipt_fail["failures"][0]["test_id"], "MIN-T-001")
            self.assertEqual(receipt_fail["failures"][0]["contracts"], ["MIN.CALC.ADDSUB.001"])

            calc.write_text(original_calc, encoding="utf-8")
            run_restored = Path(tmp) / "run-restored"
            rc = cli_main(
                [
                    "check",
                    "--project",
                    str(project),
                    "--manifest",
                    str(manifest),
                    "--policy",
                    str(pr_policy),
                    "--tier",
                    "pr",
                    "--out",
                    str(run_restored),
                ]
            )
            self.assertEqual(rc, int(ExitCode.PASS))
            receipt_restored = json.loads((run_restored / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt_restored["counts"], receipt_pass["counts"])

            run_inc = Path(tmp) / "run-inconclusive"
            rc = cli_main(
                [
                    "check",
                    "--project",
                    str(project),
                    "--manifest",
                    str(manifest),
                    "--policy",
                    str(rel_policy),
                    "--tier",
                    "release",
                    "--out",
                    str(run_inc),
                ]
            )
            self.assertEqual(rc, int(ExitCode.INCONCLUSIVE))
            receipt_inc = json.loads((run_inc / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt_inc["gate"], "INCONCLUSIVE")
            self.assertEqual(receipt_inc["skips"][0]["test_id"], "MIN-T-HW-001")

    def test_explain_reports_selection_and_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = ROOT / "examples" / "minimal"
            plan_path = Path(tmp) / "plan.json"
            rc = cli_main(
                [
                    "plan",
                    "--project",
                    str(project),
                    "--manifest",
                    str(project / "testtube.manifest.json"),
                    "--tier",
                    "pr",
                    "--out",
                    str(plan_path),
                ]
            )
            self.assertEqual(rc, int(ExitCode.PASS))
            self.assertEqual(
                cli_main(["explain", "--plan", str(plan_path), "--test", "MIN-T-001"]),
                int(ExitCode.PASS),
            )
            self.assertEqual(
                cli_main(["explain", "--plan", str(plan_path), "--test", "MIN-T-HW-001"]),
                int(ExitCode.PASS),
            )
            self.assertEqual(
                cli_main(["explain", "--plan", str(plan_path), "--test", "NO-SUCH-TEST"]),
                int(ExitCode.CONFIG_ERROR),
            )


if __name__ == "__main__":
    unittest.main()
