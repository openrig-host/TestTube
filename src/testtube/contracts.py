"""Strict validation, security checks, and canonical hashing for TestTube JSON inputs."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from testtube.constants import (
    DEFAULT_GLOBAL_BUDGET_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    FORBIDDEN_SHELL_EXECUTABLES,
    PYTHON_TOKEN,
    SCHEMA_VERSION,
    AdapterKind,
    ContractStatus,
    RiskLevel,
)
from testtube.models import (
    Contract,
    ExcludedTest,
    KnownFailureRule,
    Manifest,
    PlannedTest,
    Policy,
    RunPlan,
    TestDefinition,
)

ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class ValidationError(ValueError):
    """Raised when a manifest, policy, plan, or path violates schema or safety rules."""


def canonical_sha256(payload: Any) -> str:
    """Compute a deterministic SHA-256 hex digest for JSON-compatible data."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValidationError(f"JSON file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValidationError(f"Expected JSON object at root of {path}")
    return raw


def _require_schema_version(raw: dict[str, Any], label: str) -> int:
    version = raw.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise ValidationError(f"{label}: expected schema_version {SCHEMA_VERSION}, got {version!r}")
    return version


def _require_non_empty_str(raw: dict[str, Any], field_name: str, context: str) -> str:
    value = raw.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{context}: '{field_name}' must be a non-empty string")
    return value.strip()


def _optional_str(raw: dict[str, Any], field_name: str, context: str, default: str = "") -> str:
    value = raw.get(field_name, default)
    if not isinstance(value, str):
        raise ValidationError(f"{context}: '{field_name}' must be a string")
    return value.strip()


def _require_id(value: str, context: str) -> str:
    if not ID_PATTERN.match(value):
        raise ValidationError(f"{context}: invalid identifier {value!r}")
    return value


def _optional_bool(raw: dict[str, Any], field_name: str, context: str, default: bool) -> bool:
    value = raw.get(field_name, default)
    if not isinstance(value, bool):
        raise ValidationError(f"{context}: '{field_name}' must be a boolean")
    return value


def _optional_positive_float(raw: dict[str, Any], field_name: str, context: str, default: float) -> float:
    value = raw.get(field_name, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValidationError(f"{context}: '{field_name}' must be a positive number")
    return float(value)


def _optional_str_tuple(raw: dict[str, Any], field_name: str, context: str) -> tuple[str, ...]:
    value = raw.get(field_name, [])
    if not isinstance(value, list):
        raise ValidationError(f"{context}: '{field_name}' must be a list of strings")
    items: list[str] = []
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            raise ValidationError(f"{context}: '{field_name}' entries must be non-empty strings")
        items.append(entry.strip())
    return tuple(items)


def validate_relative_path(raw_path: str, context: str) -> str:
    """Reject absolute paths, null bytes, and parent-directory traversal."""
    if not raw_path or "\x00" in raw_path:
        raise ValidationError(f"{context}: invalid path {raw_path!r}")
    normalized = raw_path.replace("\\", "/")
    if PurePosixPath(normalized).is_absolute() or PureWindowsPath(raw_path).is_absolute():
        raise ValidationError(f"{context}: path must be project-relative: {raw_path!r}")
    if normalized.startswith("/") or (len(raw_path) >= 2 and raw_path[1] == ":"):
        raise ValidationError(f"{context}: path must be project-relative: {raw_path!r}")
    parts = PurePosixPath(normalized).parts
    if any(part == ".." for part in parts):
        raise ValidationError(f"{context}: path traversal is forbidden: {raw_path!r}")
    return normalized


def resolve_project_subpath(project_root: Path, rel_path: str, context: str) -> Path:
    """Resolve a validated relative path and ensure it stays within project_root."""
    safe_rel = validate_relative_path(rel_path, context)
    root_resolved = project_root.resolve()
    candidate = (root_resolved / safe_rel).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise ValidationError(f"{context}: resolved path escapes project root: {rel_path!r}") from exc
    return candidate


def validate_command_argv(raw_command: Any, context: str) -> tuple[str, ...]:
    """Validate that command is an explicit argv list and does not invoke a shell wrapper."""
    if not isinstance(raw_command, list) or not raw_command:
        raise ValidationError(f"{context}: 'command' must be a non-empty list of argument strings")
    argv: list[str] = []
    for idx, token in enumerate(raw_command):
        if not isinstance(token, str) or not token or "\x00" in token:
            raise ValidationError(f"{context}: 'command[{idx}]' must be a non-empty string without NUL bytes")
        argv.append(token)
    executable = argv[0]
    if executable != PYTHON_TOKEN:
        base = os.path.basename(executable).lower()
        if base in FORBIDDEN_SHELL_EXECUTABLES:
            raise ValidationError(f"{context}: shell wrapper executable is forbidden: {executable!r}")
    return tuple(argv)


def _parse_contract(raw: Any, index: int) -> Contract:
    context = f"contracts[{index}]"
    if not isinstance(raw, dict):
        raise ValidationError(f"{context}: must be an object")
    contract_id = _require_id(_require_non_empty_str(raw, "id", context), context)
    owner = _require_non_empty_str(raw, "owner", context)
    if any(ord(char) < 32 or ord(char) == 127 for char in raw["owner"]):
        owner = raw["owner"]
    intent = _require_non_empty_str(raw, "intent", context)
    status = _optional_str(raw, "status", context, ContractStatus.APPROVED.value)
    if status not in {item.value for item in ContractStatus}:
        raise ValidationError(f"{context}: invalid contract status {status!r}")
    risk = _optional_str(raw, "risk", context, RiskLevel.MEDIUM.value)
    if risk not in {item.value for item in RiskLevel}:
        raise ValidationError(f"{context}: invalid risk level {risk!r}")
    revision = _optional_str(raw, "revision", context, "1")
    notes = _optional_str(raw, "notes", context, "")
    return Contract(
        id=contract_id,
        owner=owner,
        intent=intent,
        status=status,
        risk=risk,
        revision=revision,
        notes=notes,
    )


def _parse_test_definition(raw: Any, index: int, valid_contracts: set[str]) -> TestDefinition:
    context = f"tests[{index}]"
    if not isinstance(raw, dict):
        raise ValidationError(f"{context}: must be an object")
    test_id = _require_id(_require_non_empty_str(raw, "id", context), context)
    contracts = _optional_str_tuple(raw, "contracts", context)
    if not contracts:
        raise ValidationError(f"{context}: must reference at least one contract")
    for contract_id in contracts:
        if contract_id not in valid_contracts:
            raise ValidationError(f"{context}: unknown contract reference {contract_id!r}")

    adapter_raw = _require_non_empty_str(raw, "adapter", context)
    try:
        adapter = AdapterKind(adapter_raw)
    except ValueError as exc:
        raise ValidationError(f"{context}: unsupported adapter {adapter_raw!r}") from exc

    tier = _optional_str(raw, "tier", context, "pr")
    timeout_seconds = _optional_positive_float(raw, "timeout_seconds", context, DEFAULT_TIMEOUT_SECONDS)
    enabled = _optional_bool(raw, "enabled", context, True)
    required = _optional_bool(raw, "required", context, True)

    command: tuple[str, ...] = ()
    native_selector = ""
    if adapter is AdapterKind.COMMAND:
        command = validate_command_argv(raw.get("command"), context)
        if raw.get("native_selector"):
            native_selector = _optional_str(raw, "native_selector", context)
    elif adapter is AdapterKind.CTEST:
        native_selector = _require_non_empty_str(raw, "native_selector", context)
        try:
            re.compile(native_selector)
        except re.error as exc:
            raise ValidationError(f"{context}: invalid regex native_selector {native_selector!r}: {exc}") from exc
        if "command" in raw and raw["command"] not in (None, [], ""):
            raise ValidationError(f"{context}: ctest adapter must not specify 'command'")

    cwd_raw = _optional_str(raw, "cwd", context, "")
    cwd = validate_relative_path(cwd_raw, f"{context}.cwd") if cwd_raw else ""

    build_dir_raw = _optional_str(raw, "build_dir", context, "")
    build_dir = validate_relative_path(build_dir_raw, f"{context}.build_dir") if build_dir_raw else ""

    paths_raw = _optional_str_tuple(raw, "paths", context)
    paths = tuple(validate_relative_path(entry, f"{context}.paths") for entry in paths_raw)

    tags = _optional_str_tuple(raw, "tags", context)
    required_capabilities = _optional_str_tuple(raw, "required_capabilities", context)
    exclusive_resources = _optional_str_tuple(raw, "exclusive_resources", context)
    description = _optional_str(raw, "description", context, "")

    return TestDefinition(
        id=test_id,
        contracts=contracts,
        adapter=adapter,
        tier=tier,
        timeout_seconds=timeout_seconds,
        enabled=enabled,
        required=required,
        command=command,
        native_selector=native_selector,
        build_dir=build_dir,
        cwd=cwd,
        paths=paths,
        tags=tags,
        required_capabilities=required_capabilities,
        exclusive_resources=exclusive_resources,
        description=description,
    )


def _dedup_strings(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return tuple(result)


def _parse_fallback_config(raw: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Parse optional fallback glob/prefix configuration from a manifest."""
    globs: list[str] = list(_optional_str_tuple(raw, "fallback_globs", "manifest"))
    prefixes: list[str] = list(_optional_str_tuple(raw, "fallback_prefixes", "manifest"))

    impact_raw = raw.get("impact")
    if impact_raw is not None:
        if not isinstance(impact_raw, dict):
            raise ValidationError("manifest: 'impact' must be an object")
        globs.extend(_optional_str_tuple(impact_raw, "fallback_globs", "manifest.impact"))
        prefixes.extend(_optional_str_tuple(impact_raw, "fallback_prefixes", "manifest.impact"))
        # Accept common aliases for global fallback file lists.
        if "global_files" in impact_raw:
            globs.extend(_optional_str_tuple(impact_raw, "global_files", "manifest.impact"))
        if "global_globs" in impact_raw:
            globs.extend(_optional_str_tuple(impact_raw, "global_globs", "manifest.impact"))
        if "global_prefixes" in impact_raw:
            prefixes.extend(_optional_str_tuple(impact_raw, "global_prefixes", "manifest.impact"))
    return _dedup_strings(globs), _dedup_strings(prefixes)


def parse_manifest(raw: dict[str, Any], source_path: str = "") -> Manifest:
    schema_version = _require_schema_version(raw, "manifest")
    project = _require_non_empty_str(raw, "project", "manifest")

    raw_contracts = raw.get("contracts")
    if not isinstance(raw_contracts, list) or not raw_contracts:
        raise ValidationError("manifest: 'contracts' must be a non-empty list")
    contracts: list[Contract] = []
    seen_contracts: set[str] = set()
    for idx, item in enumerate(raw_contracts):
        contract = _parse_contract(item, idx)
        if contract.id in seen_contracts:
            raise ValidationError(f"manifest: duplicate contract id {contract.id!r}")
        seen_contracts.add(contract.id)
        contracts.append(contract)

    raw_tests = raw.get("tests")
    if not isinstance(raw_tests, list) or not raw_tests:
        raise ValidationError("manifest: 'tests' must be a non-empty list")
    tests: list[TestDefinition] = []
    seen_tests: set[str] = set()
    for idx, item in enumerate(raw_tests):
        test_def = _parse_test_definition(item, idx, seen_contracts)
        if test_def.id in seen_tests:
            raise ValidationError(f"manifest: duplicate test id {test_def.id!r}")
        seen_tests.add(test_def.id)
        tests.append(test_def)

    fallback_globs, fallback_prefixes = _parse_fallback_config(raw)

    hash_payload: dict[str, Any] = {
        "schema_version": schema_version,
        "project": project,
        "contracts": [c.to_dict() for c in contracts],
        "tests": [t.to_dict() for t in tests],
    }
    if fallback_globs:
        hash_payload["fallback_globs"] = list(fallback_globs)
    if fallback_prefixes:
        hash_payload["fallback_prefixes"] = list(fallback_prefixes)
    return Manifest(
        schema_version=schema_version,
        project=project,
        contracts=tuple(contracts),
        tests=tuple(tests),
        manifest_hash=canonical_sha256(hash_payload),
        source_path=source_path,
        fallback_globs=fallback_globs,
        fallback_prefixes=fallback_prefixes,
    )


def load_manifest(path: Path) -> Manifest:
    return parse_manifest(load_json_object(path), source_path=str(path.resolve()))


def parse_policy(raw: dict[str, Any], source_path: str = "") -> Policy:
    schema_version = _require_schema_version(raw, "policy")
    name = _require_non_empty_str(raw, "name", "policy")
    tier = _optional_str(raw, "tier", "policy", "pr")
    require_clean_tree = _optional_bool(raw, "require_clean_tree", "policy", False)
    allow_known_failures = _optional_bool(raw, "allow_known_failures", "policy", False)
    require_release_eligible = _optional_bool(raw, "require_release_eligible", "policy", False)
    required_tiers = _optional_str_tuple(raw, "required_tiers", "policy")
    required_tags = _optional_str_tuple(raw, "required_tags", "policy")
    global_budget_seconds = _optional_positive_float(
        raw, "global_budget_seconds", "policy", DEFAULT_GLOBAL_BUDGET_SECONDS
    )

    raw_known = raw.get("known_failures", [])
    if not isinstance(raw_known, list):
        raise ValidationError("policy: 'known_failures' must be a list")
    known_rules: list[KnownFailureRule] = []
    for idx, entry in enumerate(raw_known):
        ctx = f"policy.known_failures[{idx}]"
        if not isinstance(entry, dict):
            raise ValidationError(f"{ctx}: must be an object")
        known_rules.append(
            KnownFailureRule(
                test_id=_require_id(_require_non_empty_str(entry, "test_id", ctx), ctx),
                issue=_require_non_empty_str(entry, "issue", ctx),
                baseline_sha=_optional_str(entry, "baseline_sha", ctx, ""),
                expires=_optional_str(entry, "expires", ctx, ""),
                reason=_optional_str(entry, "reason", ctx, ""),
            )
        )

    hash_payload = {
        "schema_version": schema_version,
        "name": name,
        "tier": tier,
        "require_clean_tree": require_clean_tree,
        "allow_known_failures": allow_known_failures,
        "require_release_eligible": require_release_eligible,
        "required_tiers": list(required_tiers),
        "required_tags": list(required_tags),
        "known_failures": [rule.to_dict() for rule in known_rules],
        "global_budget_seconds": global_budget_seconds,
    }
    return Policy(
        schema_version=schema_version,
        name=name,
        tier=tier,
        require_clean_tree=require_clean_tree,
        allow_known_failures=allow_known_failures,
        require_release_eligible=require_release_eligible,
        required_tiers=required_tiers,
        required_tags=required_tags,
        known_failures=tuple(known_rules),
        global_budget_seconds=global_budget_seconds,
        policy_hash=canonical_sha256(hash_payload),
        source_path=source_path,
    )


def load_policy(path: Path) -> Policy:
    return parse_policy(load_json_object(path), source_path=str(path.resolve()))


_IMPACT_STRING_ARRAYS = (
    "changed_files",
    "coverage_gaps",
    "affected_contracts",
    "unmapped_files",
    "deleted_tests",
    "disabled_tests",
)
_IMPACT_STRING_FIELDS = (
    "base_ref",
    "head_ref",
    "base_sha",
    "head_sha",
    "comparison_method",
    "fallback_reason",
    "git_error",
)
_IMPACT_BOOL_FIELDS = ("fallback", "git_ok")


def _validate_impact_summary(impact_summary: dict[str, Any]) -> None:
    """Fail closed on malformed ``impact_summary`` types (per plan schema)."""
    for key in _IMPACT_STRING_ARRAYS:
        if key in impact_summary:
            value = impact_summary[key]
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValidationError(f"plan: impact_summary.{key} must be a list of strings")
    for key in _IMPACT_STRING_FIELDS:
        if key in impact_summary and not isinstance(impact_summary[key], str):
            raise ValidationError(f"plan: impact_summary.{key} must be a string")
    for key in _IMPACT_BOOL_FIELDS:
        if key in impact_summary and not isinstance(impact_summary[key], bool):
            raise ValidationError(f"plan: impact_summary.{key} must be a boolean")
    if "changes" in impact_summary:
        changes = impact_summary["changes"]
        if not isinstance(changes, list) or not all(isinstance(item, dict) for item in changes):
            raise ValidationError("plan: impact_summary.changes must be a list of objects")


def parse_plan(raw: dict[str, Any]) -> RunPlan:
    schema_version = _require_schema_version(raw, "plan")
    project = _require_non_empty_str(raw, "project", "plan")
    tier = _require_non_empty_str(raw, "tier", "plan")
    baseline_sha = _optional_str(raw, "baseline_sha", "plan", "unknown")
    candidate_sha = _optional_str(raw, "candidate_sha", "plan", "unknown")
    manifest_hash = _require_non_empty_str(raw, "manifest_hash", "plan")
    policy_hash = _optional_str(raw, "policy_hash", "plan", "")
    fallback_reason = _optional_str(raw, "fallback_reason", "plan", "")
    created_at = _require_non_empty_str(raw, "created_at", "plan")
    global_budget_seconds = _optional_positive_float(
        raw, "global_budget_seconds", "plan", DEFAULT_GLOBAL_BUDGET_SECONDS
    )
    plan_hash = _require_non_empty_str(raw, "plan_hash", "plan")

    impact_summary_raw = raw.get("impact_summary", {})
    if not isinstance(impact_summary_raw, dict):
        raise ValidationError("plan: 'impact_summary' must be an object")
    impact_summary = dict(impact_summary_raw)
    _validate_impact_summary(impact_summary)

    raw_selected = raw.get("selected")
    if not isinstance(raw_selected, list):
        raise ValidationError("plan: 'selected' must be a list")
    selected: list[PlannedTest] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_selected):
        ctx = f"plan.selected[{idx}]"
        if not isinstance(entry, dict) or not isinstance(entry.get("test"), dict):
            raise ValidationError(f"{ctx}: must contain a 'test' object")
        t_raw = entry["test"]
        test_contracts = _optional_str_tuple(t_raw, "contracts", f"{ctx}.test")
        if not test_contracts:
            raise ValidationError(f"{ctx}.test: must reference at least one contract")
        adapter = AdapterKind(_require_non_empty_str(t_raw, "adapter", f"{ctx}.test"))
        test_def = _parse_test_definition(t_raw, idx, set(test_contracts))
        if test_def.adapter is not adapter:
            raise ValidationError(f"{ctx}.test: adapter mismatch")
        if test_def.id in seen_ids:
            raise ValidationError(f"plan: duplicate selected test id {test_def.id!r}")
        seen_ids.add(test_def.id)
        required = _optional_bool(entry, "required", ctx, test_def.required)
        selection_reason = _require_non_empty_str(entry, "selection_reason", ctx)
        selected.append(
            PlannedTest(
                test=test_def,
                required=required,
                selection_reason=selection_reason,
                matched_changed_files=_optional_str_tuple(entry, "matched_changed_files", ctx),
            )
        )

    raw_excluded = raw.get("excluded", [])
    if not isinstance(raw_excluded, list):
        raise ValidationError("plan: 'excluded' must be a list")
    excluded: list[ExcludedTest] = []
    for idx, entry in enumerate(raw_excluded):
        ctx = f"plan.excluded[{idx}]"
        if not isinstance(entry, dict):
            raise ValidationError(f"{ctx}: must be an object")
        excluded.append(
            ExcludedTest(
                test_id=_require_id(_require_non_empty_str(entry, "test_id", ctx), ctx),
                tier=_optional_str(entry, "tier", ctx, ""),
                reason=_require_non_empty_str(entry, "reason", ctx),
                tags=_optional_str_tuple(entry, "tags", ctx),
                exclusion_reason=_optional_str(entry, "exclusion_reason", ctx, ""),
            )
        )

    return RunPlan(
        schema_version=schema_version,
        project=project,
        tier=tier,
        baseline_sha=baseline_sha,
        candidate_sha=candidate_sha,
        manifest_hash=manifest_hash,
        policy_hash=policy_hash,
        fallback_reason=fallback_reason,
        selected=tuple(selected),
        excluded=tuple(excluded),
        plan_hash=plan_hash,
        created_at=created_at,
        global_budget_seconds=global_budget_seconds,
        impact_summary=impact_summary,
    )


def load_plan(path: Path) -> RunPlan:
    return parse_plan(load_json_object(path))


def validate_build_dir(build_dir: str | Path) -> Path:
    """Validate an explicit operator-supplied build directory."""
    resolved = Path(build_dir).expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise ValidationError(f"Build directory does not exist or is not a directory: {resolved}")
    return resolved


def validate_output_dir(out_dir: str | Path) -> Path:
    """Validate a safe output directory path (no NUL bytes, must not be a filesystem root)."""
    raw = str(out_dir)
    if not raw.strip() or "\x00" in raw:
        raise ValidationError(f"Invalid output directory: {out_dir!r}")
    resolved = Path(raw).expanduser().resolve()
    if resolved == resolved.parent:
        raise ValidationError(f"Refusing to use filesystem root as output directory: {resolved}")
    return resolved
