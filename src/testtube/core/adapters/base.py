"""Base adapter interface and shared subprocess execution with bounded tree termination."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from testtube.constants import MAX_LOG_BYTES, WINDOWS_CRASH_CODES
from testtube.models import DiscoveryItem, TestDefinition, TestExecutionResult


@dataclass(frozen=True)
class AdapterContext:
    project_root: Path
    build_dir: Path | None
    build_config: str
    available_capabilities: frozenset[str]
    logs_dir: Path
    native_dir: Path


@dataclass(frozen=True)
class SubprocessOutcome:
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    duration_seconds: float
    timed_out: bool
    signal_number: int | None
    stdout_truncated: bool = False
    stderr_truncated: bool = False


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def is_crash_exit_code(exit_code: int | None) -> tuple[bool, int | None]:
    if exit_code is None:
        return False, None
    if os.name != "nt" and exit_code < 0:
        return True, -exit_code
    unsigned_code = exit_code & 0xFFFFFFFF
    if os.name == "nt" and unsigned_code in WINDOWS_CRASH_CODES:
        return True, None
    return False, None


def _read_capped(handle: BinaryIO, max_bytes: int) -> tuple[bytes, bool]:
    """Read at most max_bytes from the start of a captured stream file."""
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    handle.seek(0)
    data = handle.read(min(size, max_bytes))
    return data, size > max_bytes


def run_subprocess_isolated(
    argv: list[str],
    cwd: Path,
    timeout_seconds: float,
    extra_env: dict[str, str] | None = None,
    max_capture_bytes: int = MAX_LOG_BYTES,
) -> SubprocessOutcome:
    """Execute argv without a shell, using an isolated temporary directory and tree kill on timeout.

    Stdout/stderr stream to temporary files so a noisy child cannot exhaust
    runner memory; only the first max_capture_bytes of each stream are kept.
    """
    with tempfile.TemporaryDirectory(prefix="testtube_") as isolated_tmp:
        env = os.environ.copy()
        env["TESTTUBE_TMPDIR"] = isolated_tmp
        env["TMP"] = isolated_tmp
        env["TEMP"] = isolated_tmp
        # Verification must reflect current source: a same-size rewrite within
        # the pyc mtime granularity would otherwise reuse stale bytecode.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if extra_env:
            env.update(extra_env)

        creationflags = 0
        start_new_session = False
        if os.name == "nt":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            start_new_session = True

        with tempfile.TemporaryFile() as out_tmp, tempfile.TemporaryFile() as err_tmp:
            started = time.monotonic()
            proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env,
                stdout=out_tmp,
                stderr=err_tmp,
                shell=False,
                creationflags=creationflags,
                start_new_session=start_new_session,
            )
            timed_out = False
            try:
                proc.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                _terminate_process_tree(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            duration = time.monotonic() - started
            exit_code = None if timed_out else proc.returncode
            stdout, stdout_truncated = _read_capped(out_tmp, max_capture_bytes)
            stderr, stderr_truncated = _read_capped(err_tmp, max_capture_bytes)

        _, sig_num = is_crash_exit_code(exit_code)
        return SubprocessOutcome(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=duration,
            timed_out=timed_out,
            signal_number=sig_num,
            stdout_truncated=stdout_truncated,
            stderr_truncated=stderr_truncated,
        )


class TestAdapter(ABC):
    @abstractmethod
    def discover(self, test_def: TestDefinition, context: AdapterContext) -> DiscoveryItem:
        raise NotImplementedError

    @abstractmethod
    def execute(
        self,
        test_def: TestDefinition,
        required: bool,
        context: AdapterContext,
        timeout_seconds: float,
    ) -> TestExecutionResult:
        raise NotImplementedError
