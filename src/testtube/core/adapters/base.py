"""Base adapter interface and shared subprocess execution with bounded tree termination."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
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


class _CappedBuffer:
    """Keeps at most max_bytes while a pipe is drained without bound."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self._data = bytearray()
        self.total_bytes = 0

    def add(self, chunk: bytes) -> None:
        self.total_bytes += len(chunk)
        remaining = self.max_bytes - len(self._data)
        if remaining > 0:
            self._data.extend(chunk[:remaining])

    def result(self) -> tuple[bytes, bool]:
        return bytes(self._data), self.total_bytes > self.max_bytes


def _drain_pipe(stream: BinaryIO, buffer: _CappedBuffer) -> None:
    """Continuously drain a pipe so a noisy child never blocks on a full buffer."""
    try:
        while True:
            chunk = stream.read1(65536)
            if not chunk:
                break
            buffer.add(chunk)
    except (OSError, ValueError):
        pass


def _close_when_drained(threads: tuple[threading.Thread, ...], streams: tuple[BinaryIO, ...]) -> None:
    """Close pipe streams once their drain threads finish (detached-child case)."""
    for thread in threads:
        thread.join()
    for stream in streams:
        try:
            if stream is not None:
                stream.close()
        except OSError:
            pass


def run_subprocess_isolated(
    argv: list[str],
    cwd: Path,
    timeout_seconds: float,
    extra_env: dict[str, str] | None = None,
    max_capture_bytes: int = MAX_LOG_BYTES,
) -> SubprocessOutcome:
    """Execute argv without a shell, using an isolated temporary directory and tree kill on timeout.

    Stdout/stderr are drained on daemon threads into capped buffers, so memory
    stays bounded no matter how much the child prints. Completion waits for
    pipe EOF as well as process exit: a launcher whose children inherited its
    output handles is not reported complete until those children finish or the
    time budget expires (the same semantics as communicate()).
    """
    with tempfile.TemporaryDirectory(prefix="testtube_") as isolated_tmp:
        env = os.environ.copy()
        env["TESTTUBE_TMPDIR"] = isolated_tmp
        env["TMP"] = isolated_tmp
        env["TEMP"] = isolated_tmp
        # Verification must reflect current source: redirect the bytecode cache
        # into the fresh isolated directory so no stale .pyc can be read, and
        # disable writing new caches entirely.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = str(Path(isolated_tmp) / "pycache")
        if extra_env:
            env.update(extra_env)

        creationflags = 0
        start_new_session = False
        if os.name == "nt":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            start_new_session = True

        started = time.monotonic()
        deadline = started + timeout_seconds
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            creationflags=creationflags,
            start_new_session=start_new_session,
        )
        out_buffer = _CappedBuffer(max_capture_bytes)
        err_buffer = _CappedBuffer(max_capture_bytes)
        out_thread = threading.Thread(
            target=_drain_pipe, args=(proc.stdout, out_buffer), daemon=True
        )
        err_thread = threading.Thread(
            target=_drain_pipe, args=(proc.stderr, err_buffer), daemon=True
        )
        out_thread.start()
        err_thread.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout_seconds)
            # Process exited; wait for output EOF (children still holding the
            # pipes) within the remaining budget.
            remaining = deadline - time.monotonic()
            out_thread.join(timeout=max(0.0, remaining))
            err_thread.join(timeout=max(0.0, remaining))
            if out_thread.is_alive() or err_thread.is_alive():
                raise subprocess.TimeoutExpired(proc.args, timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            _terminate_process_tree(proc)
            grace_deadline = time.monotonic() + 5.0
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            out_thread.join(timeout=max(0.0, grace_deadline - time.monotonic()))
            err_thread.join(timeout=max(0.0, grace_deadline - time.monotonic()))

        duration = time.monotonic() - started
        exit_code = None if timed_out else proc.returncode
        stdout, stdout_truncated = out_buffer.result()
        stderr, stderr_truncated = err_buffer.result()
        if not out_thread.is_alive() and not err_thread.is_alive():
            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass
        else:
            # A detached grandchild still holds a pipe open; a reaper thread
            # closes the streams once draining finishes so no handles leak.
            threading.Thread(
                target=_close_when_drained,
                args=((out_thread, err_thread), (proc.stdout, proc.stderr)),
                daemon=True,
            ).start()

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
