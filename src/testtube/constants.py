"""Shared enums, constants, and log redaction helpers for TestTube."""

from __future__ import annotations

import re
from enum import Enum, IntEnum

SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_GLOBAL_BUDGET_SECONDS = 1800.0
MAX_LOG_BYTES = 262_144
# CTest JSON-v1 discovery output is parsed, not persisted; large native suites
# legitimately exceed the log cap, so discovery gets a larger bounded capture.
DISCOVERY_CAPTURE_BYTES = 16 * 1024 * 1024
PYTHON_TOKEN = "${PYTHON}"
DEFAULT_RUN_DIR_NAME = ".testtube-runs"
PLAN_FILENAME = "plan.json"
RESULTS_FILENAME = "results.json"
RECEIPT_FILENAME = "receipt.json"
REPORT_MD_FILENAME = "report.md"
JUNIT_FILENAME = "junit.xml"
LOGS_DIR_NAME = "logs"
REDACTED_MARKER = "[REDACTED]"


class ExitCode(IntEnum):
    PASS = 0
    FAIL = 1
    INCONCLUSIVE = 2
    CONFIG_ERROR = 3


class TestStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    TIMEOUT = "TIMEOUT"
    CRASH = "CRASH"
    SKIPPED = "SKIPPED"
    NOT_RUN = "NOT_RUN"
    FLAKY = "FLAKY"
    KNOWN_FAIL = "KNOWN_FAIL"


class GateState(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    DEV_EXCEPTION = "DEV_EXCEPTION"


class AdapterKind(str, Enum):
    COMMAND = "command"
    CTEST = "ctest"


class ContractStatus(str, Enum):
    APPROVED = "approved"
    PROPOSED = "proposed"
    DEPRECATED = "deprecated"


class RiskLevel(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


TIER_PRIORITY: dict[str, int] = {
    "smoke": 0,
    "pr": 1,
    "nightly": 2,
    "release": 3,
}

DISQUALIFYING_FAIL_STATUSES: frozenset[TestStatus] = frozenset(
    {
        TestStatus.FAIL,
        TestStatus.CRASH,
        TestStatus.TIMEOUT,
        TestStatus.FLAKY,
    }
)

INCOMPLETE_STATUSES: frozenset[TestStatus] = frozenset(
    {
        TestStatus.ERROR,
        TestStatus.NOT_RUN,
        TestStatus.SKIPPED,
    }
)

FORBIDDEN_SHELL_EXECUTABLES: frozenset[str] = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "fish",
        "dash",
        "ksh",
        "csh",
        "tcsh",
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "env",
    }
)

WINDOWS_CRASH_CODES: frozenset[int] = frozenset(
    {
        0xC0000005,  # Access violation
        0xC000001D,  # Illegal instruction
        0xC0000094,  # Integer divide by zero
        0xC00000FD,  # Stack overflow
        0xC0000374,  # Heap corruption
        0xC0000409,  # Stack buffer overrun
        0xC000041D,  # Unhandled exception in user callback
        0x80000003,  # Breakpoint
    }
)

REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s\"']+"),
        rf"\1{REDACTED_MARKER}",
    ),
    (
        re.compile(r"\b(gh[pousr]_[A-Za-z0-9_]{20,})\b"),
        REDACTED_MARKER,
    ),
    (
        re.compile(r"\b(github_pat_[A-Za-z0-9_]{20,})\b"),
        REDACTED_MARKER,
    ),
    (
        re.compile(r"\b(sk-[A-Za-z0-9_-]{20,})\b"),
        REDACTED_MARKER,
    ),
    (
        re.compile(r"(?i)([?&](?:token|access_token|api_key|apikey|key|secret)=)[^&\s\"']+"),
        rf"\1{REDACTED_MARKER}",
    ),
    (
        re.compile(r"(?i)(\b(?:password|passwd|secret|api_key|apikey|access_token|token)\s*[:=]\s*['\"]?)([^\s'\",&;]+)"),
        rf"\1{REDACTED_MARKER}",
    ),
)

VS_CMAKE_CANDIDATE_PATTERNS: tuple[str, ...] = (
    r"C:\Program Files\Microsoft Visual Studio\*\*\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin",
    r"C:\Program Files (x86)\Microsoft Visual Studio\*\*\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin",
)


def redact_text(text: str) -> str:
    """Redact common credential and token shapes from text."""
    result = text
    for pattern, replacement in REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def cap_bytes(data: bytes, max_bytes: int = MAX_LOG_BYTES) -> tuple[bytes, bool]:
    """Truncate byte payloads beyond max_bytes, reporting whether truncation occurred."""
    if len(data) <= max_bytes:
        return data, False
    return data[:max_bytes], True
