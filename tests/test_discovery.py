"""Tests for discovery fail-closed semantics across command and CTest adapters."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.constants import AdapterKind, TestStatus
from testtube.contracts import parse_manifest
from testtube.core.adapters.base import AdapterContext
from testtube.core.adapters.ctest import CTestAdapter, parse_junit_xml
from testtube.core.discovery import discover_tests


def _write_fake_ctest(directory: Path, tests: list[str], executed_cases: int = 1, failed: int = 0) -> Path:
    script = directory / "fake_ctest.py"
    tests_json = json.dumps({"tests": [{"name": name} for name in tests]})
    script.write_text(
        f"""import sys
from pathlib import Path
args = sys.argv[1:]
if "--show-only=json-v1" in args:
    print({tests_json!r})
    raise SystemExit(0)
if "--output-junit" in args:
    idx = args.index("--output-junit")
    junit_path = Path(args[idx + 1])
    parts = ['<?xml version="1.0" encoding="UTF-8"?><testsuite name="fake">']
    for i in range({executed_cases}):
        if i < {failed}:
            parts.append(f'<testcase name="case_{{i}}"><failure message="boom">boom</failure></testcase>')
        else:
            parts.append(f'<testcase name="case_{{i}}"/>')
    parts.append('</testsuite>')
    junit_path.write_text(''.join(parts), encoding='utf-8')
    raise SystemExit(1 if {failed} > 0 else 0)
raise SystemExit(2)
""",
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


class TestDiscoveryAndCTestAdapter(unittest.TestCase):
    def test_zero_enabled_tests_fails_discovery(self) -> None:
        manifest = parse_manifest(
            {
                "schema_version": 1,
                "project": "empty",
                "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
                "tests": [
                    {
                        "id": "T-1",
                        "contracts": ["C.1"],
                        "adapter": "command",
                        "command": ["${PYTHON}", "-c", "pass"],
                        "enabled": False,
                    }
                ],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            report = discover_tests(manifest, Path(tmp), frozenset({"python"}))
        self.assertFalse(report.ok)
        self.assertTrue(any("zero" in err.lower() for err in report.errors))

    def test_ctest_missing_selector_fails_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_ctest = _write_fake_ctest(root, ["unit_alpha", "unit_beta"])
            manifest = parse_manifest(
                {
                    "schema_version": 1,
                    "project": "ctest-proj",
                    "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
                    "tests": [
                        {
                            "id": "T-MISS",
                            "contracts": ["C.1"],
                            "adapter": "ctest",
                            "native_selector": "^does_not_exist$",
                        }
                    ],
                }
            )
            adapter = CTestAdapter(ctest_executable=str(fake_ctest))
            report = discover_tests(
                manifest,
                root,
                frozenset({"ctest", "native-build"}),
                build_dir=root,
                adapters={AdapterKind.CTEST: adapter},
            )
        self.assertFalse(report.ok)
        self.assertFalse(report.items[0].found)
        self.assertIn("zero tests", report.items[0].reason.lower())

    def test_ctest_zero_executed_cases_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_ctest = _write_fake_ctest(root, ["selftest_unit"], executed_cases=0, failed=0)
            logs_dir = root / "logs"
            native_dir = root / "native"
            logs_dir.mkdir()
            native_dir.mkdir()
            manifest = parse_manifest(
                {
                    "schema_version": 1,
                    "project": "ctest-proj",
                    "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
                    "tests": [
                        {
                            "id": "T-ZERO",
                            "contracts": ["C.1"],
                            "adapter": "ctest",
                            "native_selector": "^selftest_unit$",
                        }
                    ],
                }
            )
            adapter = CTestAdapter(ctest_executable=str(fake_ctest))
            ctx = AdapterContext(
                project_root=root,
                build_dir=root,
                build_config="Release",
                available_capabilities=frozenset({"ctest", "native-build"}),
                logs_dir=logs_dir,
                native_dir=native_dir,
            )
            result = adapter.execute(manifest.tests[0], True, ctx, 10.0)
        self.assertEqual(result.status, TestStatus.ERROR)
        self.assertEqual(result.executed_cases, 0)
        self.assertIn("zero", result.reason.lower())

    def test_malformed_junit_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.xml"
            bad.write_text("<testsuite><unclosed>", encoding="utf-8")
            with self.assertRaises(Exception):
                parse_junit_xml(bad)


if __name__ == "__main__":
    unittest.main()
