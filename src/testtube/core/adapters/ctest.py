"""CTest adapter supporting JSON-v1 discovery and JUnit XML execution verification."""

from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from testtube.constants import DISCOVERY_CAPTURE_BYTES, TestStatus
from testtube.contracts import ValidationError, resolve_project_subpath
from testtube.core.adapters.base import (
    AdapterContext,
    TestAdapter,
    is_crash_exit_code,
    run_subprocess_isolated,
)
from testtube.core.artifacts import safe_artifact_stem, write_capped_log
from testtube.core.environment import find_ctest_executable
from testtube.models import DiscoveryItem, TestDefinition, TestExecutionResult


@dataclass(frozen=True)
class JUnitCounts:
    executed: int
    passed: int
    failed: int
    skipped: int
    disabled: int
    case_names: tuple[str, ...]
    disabled_names: tuple[str, ...]
    failure_messages: tuple[str, ...]


def parse_junit_xml(path: Path) -> JUnitCounts:
    """Parse a CTest-generated JUnit XML file into exact case counts.

    CTest marks disabled/not-run targets with a ``status`` attribute and no
    failure child; those cases are counted as disabled, never as passed.
    """
    if not path.is_file():
        raise ValidationError(f"JUnit report missing: {path}")
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8", errors="replace"))
    except ET.ParseError as exc:
        raise ValidationError(f"Malformed JUnit XML in {path}: {exc}") from exc

    cases = list(root.iter("testcase"))
    passed = 0
    failed = 0
    skipped = 0
    disabled = 0
    case_names: list[str] = []
    disabled_names: list[str] = []
    messages: list[str] = []
    for case in cases:
        name = case.attrib.get("name", "unknown")
        status_attr = (case.attrib.get("status") or "").strip().lower()
        if status_attr in {"disabled", "notrun"}:
            disabled += 1
            disabled_names.append(name)
            continue
        failure_el = case.find("failure")
        error_el = case.find("error")
        skipped_el = case.find("skipped")
        if failure_el is not None:
            failed += 1
            case_names.append(name)
            msg = failure_el.attrib.get("message") or (failure_el.text or "").strip() or "failure"
            messages.append(f"{name}: {msg}")
        elif error_el is not None:
            failed += 1
            case_names.append(name)
            msg = error_el.attrib.get("message") or (error_el.text or "").strip() or "error"
            messages.append(f"{name}: {msg}")
        elif skipped_el is not None:
            skipped += 1
        else:
            passed += 1
            case_names.append(name)
    executed = passed + failed
    return JUnitCounts(
        executed=executed,
        passed=passed,
        failed=failed,
        skipped=skipped,
        disabled=disabled,
        case_names=tuple(case_names),
        disabled_names=tuple(disabled_names),
        failure_messages=tuple(messages),
    )


def _resolve_build_dir(test_def: TestDefinition, context: AdapterContext) -> Path | None:
    if context.build_dir is not None:
        return context.build_dir.resolve()
    if test_def.build_dir:
        return resolve_project_subpath(
            context.project_root, test_def.build_dir, f"test {test_def.id}.build_dir"
        )
    default_dir = context.project_root.resolve() / "build"
    if default_dir.is_dir():
        return default_dir
    return None


def _base_ctest_argv(ctest_exe: str, build_dir: Path, build_config: str) -> list[str]:
    argv = [ctest_exe, "--test-dir", str(build_dir)]
    if build_config:
        argv.extend(["-C", build_config])
    return argv


class CTestAdapter(TestAdapter):
    def __init__(self, ctest_executable: str | None = None) -> None:
        self._ctest_override = ctest_executable

    def _ctest_exe(self) -> str | None:
        return self._ctest_override or find_ctest_executable()

    def _discover_targets(
        self,
        ctest_exe: str,
        build_dir: Path,
        build_config: str,
        selector: str,
        timeout_seconds: float = 30.0,
    ) -> tuple[tuple[str, ...], dict[str, str], str]:
        """Return (matched target names, name->executable map for all tests, error).

        The executable map covers every discovered test, not only selector
        matches, so CTest fixtures that run alongside matched targets are
        included in artifact provenance.
        """
        argv = _base_ctest_argv(ctest_exe, build_dir, build_config) + ["--show-only=json-v1"]
        outcome = run_subprocess_isolated(
            argv,
            cwd=build_dir,
            timeout_seconds=timeout_seconds,
            max_capture_bytes=DISCOVERY_CAPTURE_BYTES,
        )
        if outcome.timed_out:
            return (), {}, "CTest discovery timed out"
        if outcome.exit_code != 0:
            err = outcome.stderr.decode("utf-8", errors="replace").strip()
            out = outcome.stdout.decode("utf-8", errors="replace").strip()
            return (), {}, f"CTest discovery failed (exit={outcome.exit_code}): {err or out}"
        if outcome.stdout_truncated:
            return (), {}, "CTest discovery output exceeded the capture cap"
        try:
            payload = json.loads(outcome.stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            return (), {}, f"Invalid CTest JSON-v1 discovery output: {exc}"
        raw_tests = payload.get("tests")
        if not isinstance(raw_tests, list):
            return (), {}, "CTest JSON-v1 discovery output missing 'tests' list"
        pattern = re.compile(selector)
        matched: list[str] = []
        exe_by_name: dict[str, str] = {}
        for entry in raw_tests:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not isinstance(name, str):
                continue
            command = entry.get("command")
            if isinstance(command, list) and command and isinstance(command[0], str):
                exe_path = Path(command[0])
                if not exe_path.is_absolute():
                    exe_path = build_dir / exe_path
                resolved = exe_path.resolve()
                if resolved.is_file():
                    exe_by_name[name] = str(resolved)
            if pattern.search(name):
                matched.append(name)
        return tuple(sorted(matched)), exe_by_name, ""

    def discover(self, test_def: TestDefinition, context: AdapterContext) -> DiscoveryItem:
        missing_caps = tuple(
            sorted(cap for cap in test_def.required_capabilities if cap not in context.available_capabilities)
        )
        ctest_exe = self._ctest_exe()
        if not ctest_exe:
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason="ctest executable not found",
            )
        try:
            build_dir = _resolve_build_dir(test_def, context)
        except ValidationError as exc:
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason=str(exc),
            )
        if build_dir is None or not build_dir.is_dir():
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason="CTest build directory not available (pass --build-dir)",
            )
        matched, _exe_by_name, error = self._discover_targets(
            ctest_exe, build_dir, context.build_config, test_def.native_selector
        )
        if error:
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason=error,
            )
        if not matched:
            return DiscoveryItem(
                test_id=test_def.id,
                adapter=test_def.adapter.value,
                found=False,
                matched_targets=(),
                missing_capabilities=missing_caps,
                reason=f"CTest selector matched zero tests: {test_def.native_selector}",
            )
        return DiscoveryItem(
            test_id=test_def.id,
            adapter=test_def.adapter.value,
            found=True,
            matched_targets=matched,
            missing_capabilities=missing_caps,
            reason=f"matched {len(matched)} CTest target(s)",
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
        junit_path = context.native_dir / f"{stem}.junit.xml"

        ctest_exe = self._ctest_exe()
        if not ctest_exe:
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
                command=(),
                cwd=str(context.project_root),
                reason="ctest executable not found",
            )

        try:
            build_dir = _resolve_build_dir(test_def, context)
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
                command=(),
                cwd=str(context.project_root),
                reason=str(exc),
            )

        if build_dir is None or not build_dir.is_dir():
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
                command=(),
                cwd=str(context.project_root),
                reason="CTest build directory not available (pass --build-dir)",
            )

        disc_started = time.monotonic()
        matched, exe_by_name, disc_err = self._discover_targets(
            ctest_exe,
            build_dir,
            context.build_config,
            test_def.native_selector,
            timeout_seconds=min(30.0, timeout_seconds),
        )
        disc_elapsed = time.monotonic() - disc_started
        executables = tuple(sorted({exe_by_name[name] for name in matched if name in exe_by_name}))
        if disc_err or not matched:
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.ERROR,
                exit_code=None,
                duration_seconds=disc_elapsed,
                executed_cases=0,
                passed_cases=0,
                failed_cases=0,
                skipped_cases=0,
                command=(),
                cwd=str(build_dir),
                reason=disc_err or f"CTest selector matched zero tests: {test_def.native_selector}",
                artifact_paths=executables,
            )

        remaining = timeout_seconds - disc_elapsed
        if remaining <= 0:
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.TIMEOUT,
                exit_code=None,
                duration_seconds=disc_elapsed,
                executed_cases=0,
                passed_cases=0,
                failed_cases=1,
                skipped_cases=0,
                command=(),
                cwd=str(build_dir),
                reason=f"CTest discovery consumed the entire {timeout_seconds:.1f}s test budget",
                matched_targets=matched,
                artifact_paths=executables,
                timed_out=True,
            )

        argv = _base_ctest_argv(ctest_exe, build_dir, context.build_config) + [
            "-R",
            test_def.native_selector,
            "--output-on-failure",
            "--output-junit",
            str(junit_path),
        ]
        outcome = run_subprocess_isolated(argv, cwd=build_dir, timeout_seconds=remaining)
        out_trunc, out_preview = write_capped_log(
            stdout_path, outcome.stdout, truncated=outcome.stdout_truncated
        )
        err_trunc, err_preview = write_capped_log(
            stderr_path, outcome.stderr, truncated=outcome.stderr_truncated
        )

        crashed, _ = is_crash_exit_code(outcome.exit_code)
        if outcome.timed_out:
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.TIMEOUT,
                exit_code=None,
                duration_seconds=outcome.duration_seconds,
                executed_cases=0,
                passed_cases=0,
                failed_cases=1,
                skipped_cases=0,
                command=tuple(argv),
                cwd=str(build_dir),
                stdout_log=f"logs/{stdout_path.name}",
                stderr_log=f"logs/{stderr_path.name}",
                native_report=f"native/{junit_path.name}" if junit_path.is_file() else "",
                summary=err_preview or out_preview,
                reason=f"CTest timed out after {remaining:.1f}s",
                matched_targets=matched,
                truncated_logs=out_trunc or err_trunc,
                timed_out=True,
                signal_number=outcome.signal_number,
                artifact_paths=executables,
            )

        try:
            junit = parse_junit_xml(junit_path)
        except ValidationError as exc:
            status = TestStatus.CRASH if crashed else TestStatus.ERROR
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=status,
                exit_code=outcome.exit_code,
                duration_seconds=outcome.duration_seconds,
                executed_cases=0,
                passed_cases=0,
                failed_cases=0,
                skipped_cases=0,
                command=tuple(argv),
                cwd=str(build_dir),
                stdout_log=f"logs/{stdout_path.name}",
                stderr_log=f"logs/{stderr_path.name}",
                summary=err_preview or out_preview,
                reason=str(exc),
                matched_targets=matched,
                truncated_logs=out_trunc or err_trunc,
                signal_number=outcome.signal_number,
                artifact_paths=executables,
            )

        executed_names = set(junit.case_names)
        disabled_names = set(junit.disabled_names)
        matched_set = set(matched)
        missing = sorted(matched_set - executed_names - disabled_names)
        disabled_matched = sorted(matched_set & disabled_names)
        # Artifact provenance covers everything the report shows ran, including
        # CTest fixtures that executed alongside the matched targets.
        reported_names = executed_names | disabled_names
        artifact_paths = tuple(
            sorted(
                {
                    exe_by_name[name]
                    for name in (matched_set | reported_names)
                    if name in exe_by_name
                }
            )
        )

        if junit.executed == 0 and not disabled_matched:
            return TestExecutionResult(
                test_id=test_def.id,
                contracts=test_def.contracts,
                adapter=test_def.adapter.value,
                required=required,
                status=TestStatus.ERROR,
                exit_code=outcome.exit_code,
                duration_seconds=outcome.duration_seconds,
                executed_cases=0,
                passed_cases=0,
                failed_cases=junit.failed,
                skipped_cases=junit.skipped + junit.disabled,
                command=tuple(argv),
                cwd=str(build_dir),
                stdout_log=f"logs/{stdout_path.name}",
                stderr_log=f"logs/{stderr_path.name}",
                native_report=f"native/{junit_path.name}",
                summary=err_preview or out_preview,
                reason="CTest executed zero test cases",
                matched_targets=matched,
                truncated_logs=out_trunc or err_trunc,
                artifact_paths=artifact_paths,
            )

        if crashed:
            status = TestStatus.CRASH
            reason = f"CTest terminated abnormally (exit={outcome.exit_code})"
        elif outcome.exit_code != 0 or junit.failed > 0:
            status = TestStatus.FAIL
            reason = "; ".join(junit.failure_messages) if junit.failure_messages else f"CTest exited {outcome.exit_code}"
        elif missing:
            status = TestStatus.ERROR
            reason = f"CTest report is missing discovered target(s): {', '.join(missing)}"
        elif disabled_matched:
            status = TestStatus.SKIPPED
            reason = f"CTest target(s) disabled or not run: {', '.join(disabled_matched)}"
        else:
            status = TestStatus.PASS
            reason = ""

        return TestExecutionResult(
            test_id=test_def.id,
            contracts=test_def.contracts,
            adapter=test_def.adapter.value,
            required=required,
            status=status,
            exit_code=outcome.exit_code,
            duration_seconds=outcome.duration_seconds,
            executed_cases=junit.executed,
            passed_cases=junit.passed,
            failed_cases=junit.failed,
            skipped_cases=junit.skipped + junit.disabled,
            command=tuple(argv),
            cwd=str(build_dir),
            stdout_log=f"logs/{stdout_path.name}",
            stderr_log=f"logs/{stderr_path.name}",
            native_report=f"native/{junit_path.name}",
            summary=err_preview or out_preview,
            reason=reason,
            matched_targets=matched,
            truncated_logs=out_trunc or err_trunc,
            signal_number=outcome.signal_number,
            artifact_paths=artifact_paths,
        )
