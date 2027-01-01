"""Tests for subprocess isolation, timeout tree kill, log capping, and redaction."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.adapt.planner import build_plan
from testtube.constants import MAX_LOG_BYTES, REDACTED_MARKER, TestStatus, redact_text
from testtube.contracts import parse_manifest
from testtube.core.runner import execute_plan


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class TestRunnerIsolation(unittest.TestCase):
    def test_pass_fail_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            out = Path(tmp) / "run"
            root.mkdir()
            (root / "ok.py").write_text("print('token=supersecret123')\n", encoding="utf-8")
            (root / "bad.py").write_text(
                "import sys\nprint('Authorization: Bearer abcdef123456', file=sys.stderr)\nsys.exit(3)\n",
                encoding="utf-8",
            )
            manifest = parse_manifest(
                {
                    "schema_version": 1,
                    "project": "runner-test",
                    "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
                    "tests": [
                        {
                            "id": "T-OK",
                            "contracts": ["C.1"],
                            "adapter": "command",
                            "command": ["${PYTHON}", "ok.py"],
                        },
                        {
                            "id": "T-BAD",
                            "contracts": ["C.1"],
                            "adapter": "command",
                            "command": ["${PYTHON}", "bad.py"],
                        },
                    ],
                }
            )
            plan = build_plan(manifest, tier="pr")
            results = execute_plan(plan, root, out)
            by_id = {item.test_id: item for item in results.results}
            self.assertEqual(by_id["T-OK"].status, TestStatus.PASS)
            self.assertEqual(by_id["T-BAD"].status, TestStatus.FAIL)
            ok_log = (out / by_id["T-OK"].stdout_log).read_text(encoding="utf-8")
            bad_log = (out / by_id["T-BAD"].stderr_log).read_text(encoding="utf-8")
            self.assertNotIn("supersecret123", ok_log)
            self.assertIn(REDACTED_MARKER, ok_log)
            self.assertNotIn("abcdef123456", bad_log)
            self.assertIn(REDACTED_MARKER, bad_log)

    def test_timeout_kills_process_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            out = Path(tmp) / "run"
            root.mkdir()
            pid_file = root / "child.pid"
            (root / "hang.py").write_text(
                f"""import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
with open({str(pid_file)!r}, "w", encoding="utf-8") as handle:
    handle.write(str(child.pid))
time.sleep(30)
""",
                encoding="utf-8",
            )
            manifest = parse_manifest(
                {
                    "schema_version": 1,
                    "project": "timeout-test",
                    "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
                    "tests": [
                        {
                            "id": "T-HANG",
                            "contracts": ["C.1"],
                            "adapter": "command",
                            "command": ["${PYTHON}", "hang.py"],
                            "timeout_seconds": 1.0,
                        }
                    ],
                }
            )
            plan = build_plan(manifest, tier="pr")
            results = execute_plan(plan, root, out)
            self.assertEqual(results.results[0].status, TestStatus.TIMEOUT)
            self.assertTrue(results.results[0].timed_out)
            if pid_file.is_file():
                child_pid = int(pid_file.read_text(encoding="utf-8").strip())
                time.sleep(0.3)
                self.assertFalse(_pid_alive(child_pid), f"grandchild PID {child_pid} survived timeout kill")

    def test_log_capping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            out = Path(tmp) / "run"
            root.mkdir()
            size = MAX_LOG_BYTES + 20_000
            (root / "noisy.py").write_text(f"print('A' * {size})\n", encoding="utf-8")
            manifest = parse_manifest(
                {
                    "schema_version": 1,
                    "project": "cap-test",
                    "contracts": [{"id": "C.1", "owner": "doc", "intent": "x"}],
                    "tests": [
                        {
                            "id": "T-NOISY",
                            "contracts": ["C.1"],
                            "adapter": "command",
                            "command": ["${PYTHON}", "noisy.py"],
                        }
                    ],
                }
            )
            plan = build_plan(manifest, tier="pr")
            results = execute_plan(plan, root, out)
            self.assertTrue(results.results[0].truncated_logs)
            log_text = (out / results.results[0].stdout_log).read_text(encoding="utf-8")
            self.assertIn("log truncated", log_text)

    def test_redact_text_handles_common_tokens(self) -> None:
        sample = "url=https://host/api?token=abc123 ghp_123456789012345678901234567890"
        redacted = redact_text(sample)
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("ghp_1234567890", redacted)


if __name__ == "__main__":
    unittest.main()
