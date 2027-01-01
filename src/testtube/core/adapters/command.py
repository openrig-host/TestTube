"""Command adapter executing explicit argv arrays without shell invocation."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from testtube.constants import PYTHON_TOKEN, TestStatus
from testtube.contracts import ValidationError, resolve_project_subpath
from testtube.core.adapters.base import (
    AdapterContext,
    TestAdapter,
    is_crash_exit_code,
    run_subprocess_isolated,
)
from testtube.core.artifacts import safe_artifact_stem, write_capped_log
from testtube.models import DiscoveryItem, TestDefinition, TestExecutionResult


def _resolve_argv(test_def: TestDefinition, cwd: Path) -> list[str]:
    argv = list(test_def.command)
    if not argv:
        raise ValidationError(f"Test {test_def.id} has empty command")
    if argv[0] == PYTHON_TOKEN:
        argv[0] = sys.executable
    return argv


def _executable_exists(exe: str, cwd: Path) -> bool:
    candidate = Path(exe)
    if candidate.is_absolute():
        return candidate.is_file()
    if "/" in exe or "\\" in exe:
        return (cwd / candidate).is_file()
    return shutil.which(exe) is not None


def _resolve_cwd(test_def: TestDefinition, project_root: Path) -> Path:
    if not test_def.cwd:
        return project_root.resolve()
    return resolve_project_subpath(project_root, test_def.cwd, f"test {test_def.id}.cwd")


class CommandAdapter(TestAdapter):
    def discover(self, test_def: TestDefinition, context: AdapterContext) -> DiscoveryItem:
        missing_caps = tuple(
            sorted(cap for cap in test_def.required_capabilities if cap not in context.available_capabilities)
        )
        try:
            cwd = _resolve_cwd(test_def, context.project_root)
            argv = _resolve_argv(test_def, cwd)
        except ValidationError as exc:
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason=str(exc),
            )
        if not cwd.is_dir():
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason=f"Working directory does not exist: {cwd}",
            )
        if not _executable_exists(argv[0], cwd):
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason=f"Executable not found: {argv[0]}",
            )
        return DiscoveryItem(
            test_id=test_def.id,
            adapter=test_def.adapter.value,
            found=True,
            matched_targets=(test_def.id,),
            missing_capabilities=missing_caps,
            reason="command resolved",
        )

    def execute(
        self,
        test_def: TestDefinition,
        required: bool,
        context: AdapterContext,
        timeout_seconds: float,
    ) -> TestExecutionResult:
        stem = safe_artifact_stem(test_def.id)
        stdout_path = context.logs_dir / f"{stem}.stdout.log"
        stderr_path = context.logs_dir / f"{stem}.stderr.log"

        try:
            cwd = _resolve_cwd(test_def, context.project_root)
            argv = _resolve_argv(test_def, cwd)
        except ValidationError as exc:
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.ERROR,
                exit_code=None,
                duration_seconds=0.0,
                executed_cases=0,
                passed_cases=0,
                failed_cases=0,
                skipped_cases=0,
                command=test_def.command,
                cwd=str(context.project_root),
                reason=str(exc),
            )

        if not _executable_exists(argv[0], cwd):
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.ERROR,
                exit_code=None,
                duration_seconds=0.0,
                executed_cases=0,
                passed_cases=0,
                failed_cases=0,
                skipped_cases=0,
                command=tuple(argv),
                cwd=str(cwd),
                reason=f"Executable not found: {argv[0]}",
            )

        try:
            outcome = run_subprocess_isolated(argv, cwd=cwd, timeout_seconds=timeout_seconds)
        except OSError as exc:
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.ERROR,
                exit_code=None,
                duration_seconds=0.0,
                executed_cases=0,
                passed_cases=0,
                failed_cases=0,
                skipped_cases=0,
                command=tuple(argv),
                cwd=str(cwd),
                reason=f"Failed to launch command: {exc}",
            )

        out_trunc, out_preview = write_capped_log(
            stdout_path, outcome.stdout, truncated=outcome.stdout_truncated
        )
        err_trunc, err_preview = write_capped_log(
            stderr_path, outcome.stderr, truncated=outcome.stderr_truncated
        )

        crashed, _ = is_crash_exit_code(outcome.exit_code)
        if outcome.timed_out:
            status = TestStatus.TIMEOUT
            reason = f"Command timed out after {timeout_seconds:.1f}s"
            passed_cases = 0
            failed_cases = 1
        elif crashed:
            status = TestStatus.CRASH
            reason = f"Process terminated abnormally (exit={outcome.exit_code}, signal={outcome.signal_number})"
            passed_cases = 0
            failed_cases = 1
        elif outcome.exit_code == 0:
            status = TestStatus.PASS
            reason = ""
            passed_cases = 1
            failed_cases = 0
        else:
            status = TestStatus.FAIL
            reason = f"Command exited with status {outcome.exit_code}"
            passed_cases = 0
            failed_cases = 1

        summary = err_preview or out_preview
        return TestExecutionResult(
            test_id=test_def.id,
            contracts=test_def.contracts,
            adapter=test_def.adapter.value,
            required=required,
            status=status,
            exit_code=outcome.exit_code,
            duration_seconds=outcome.duration_seconds,
            executed_cases=1,
            passed_cases=passed_cases,
            failed_cases=failed_cases,
            skipped_cases=0,
            command=tuple(argv),
            cwd=str(cwd),
            stdout_log=f"logs/{stdout_path.name}",
            stderr_log=f"logs/{stderr_path.name}",
            summary=summary,
            reason=reason,
            matched_targets=(test_def.id,),
            truncated_logs=out_trunc or err_trunc,
            timed_out=outcome.timed_out,
            signal_number=outcome.signal_number,
        )
