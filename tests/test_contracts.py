"""Tests for manifest/policy validation, security rules, and canonical hashing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from testtube.contracts import (
    ValidationError,
    canonical_sha256,
    parse_manifest,
    parse_policy,
    validate_relative_path,
)


def _base_manifest() -> dict:
    return {
        "schema_version": 1,
        "project": "sample",
        "contracts": [
            {
                "id": "C.001",
                "owner": "docs/spec.md",
                "intent": "Returns valid result.",
            }
        ],
        "tests": [
            {
                "id": "T-001",
                "contracts": ["C.001"],
                "adapter": "command",
                "command": ["${PYTHON}", "test.py"],
                "tier": "pr",
            }
        ],
    }


class TestContractsValidation(unittest.TestCase):
    def test_valid_manifest_and_deterministic_hash(self) -> None:
        m1 = parse_manifest(_base_manifest())
        m2 = parse_manifest(_base_manifest())
        self.assertEqual(m1.manifest_hash, m2.manifest_hash)
        self.assertEqual(len(m1.tests), 1)

    def test_rejects_bool_schema_version(self) -> None:
        raw = _base_manifest()
        raw["schema_version"] = True
        with self.assertRaises(ValidationError):
            parse_manifest(raw)

    def test_rejects_duplicate_test_ids(self) -> None:
        raw = _base_manifest()
        raw["tests"].append(dict(raw["tests"][0]))
        with self.assertRaises(ValidationError):
            parse_manifest(raw)

    def test_rejects_unknown_contract_reference(self) -> None:
        raw = _base_manifest()
        raw["tests"][0]["contracts"] = ["MISSING.001"]
        with self.assertRaises(ValidationError):
            parse_manifest(raw)

    def test_rejects_string_command(self) -> None:
        raw = _base_manifest()
        raw["tests"][0]["command"] = "python test.py"
        with self.assertRaises(ValidationError):
            parse_manifest(raw)

    def test_rejects_shell_wrapper_executables(self) -> None:
        for shell_exe in ("sh", "bash", "/bin/bash", "cmd.exe", "powershell.exe", "pwsh"):
            raw = _base_manifest()
            raw["tests"][0]["command"] = [shell_exe, "-c", "echo hi"]
            with self.assertRaises(ValidationError, msg=f"expected rejection for {shell_exe}"):
                parse_manifest(raw)

    def test_rejects_path_traversal_and_absolute_paths(self) -> None:
        for bad in ("../escape", "sub/../../escape", "/etc/passwd", "C:\\Windows\\System32"):
            with self.assertRaises(ValidationError, msg=f"expected rejection for {bad}"):
                validate_relative_path(bad, "test.paths")

    def test_rejects_invalid_ctest_regex(self) -> None:
        raw = _base_manifest()
        raw["tests"][0] = {
            "id": "T-CTEST",
            "contracts": ["C.001"],
            "adapter": "ctest",
            "native_selector": "[unclosed",
        }
        with self.assertRaises(ValidationError):
            parse_manifest(raw)

    def test_policy_hash_invariant_to_key_order(self) -> None:
        p1 = parse_policy({"schema_version": 1, "name": "pr", "tier": "pr"})
        p2 = parse_policy({"tier": "pr", "name": "pr", "schema_version": 1})
        self.assertEqual(p1.policy_hash, p2.policy_hash)
        self.assertEqual(canonical_sha256({"a": 1, "b": 2}), canonical_sha256({"b": 2, "a": 1}))


if __name__ == "__main__":
    unittest.main()
