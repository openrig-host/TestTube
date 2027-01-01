"""Typed, serializable data models for TestTube manifests, plans, results, and receipts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from testtube.constants import AdapterKind, GateState, TestStatus


@dataclass(frozen=True)
class Contract:
    id: str
    owner: str
    intent: str
    status: str = "approved"
    risk: str = "medium"
    revision: str = "1"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "owner": self.owner,
            "intent": self.intent,
            "status": self.status,
            "risk": self.risk,
            "revision": self.revision,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class TestDefinition:
    id: str
    contracts: tuple[str, ...]
    adapter: AdapterKind
    tier: str
    timeout_seconds: float
    enabled: bool = True
    required: bool = True
    command: tuple[str, ...] = ()
    native_selector: str = ""
    build_dir: str = ""
    cwd: str = ""
    paths: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    exclusive_resources: tuple[str, ...] = ()
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "contracts": list(self.contracts),
            "adapter": self.adapter.value,
            "tier": self.tier,
            "timeout_seconds": self.timeout_seconds,
            "enabled": self.enabled,
            "required": self.required,
            "command": list(self.command),
            "native_selector": self.native_selector,
            "build_dir": self.build_dir,
            "cwd": self.cwd,
            "paths": list(self.paths),
            "tags": list(self.tags),
            "required_capabilities": list(self.required_capabilities),
            "exclusive_resources": list(self.exclusive_resources),
            "description": self.description,
        }


@dataclass(frozen=True)
class Manifest:
    schema_version: int
    project: str
    contracts: tuple[Contract, ...]
    tests: tuple[TestDefinition, ...]
    manifest_hash: str
    source_path: str = ""
    fallback_globs: tuple[str, ...] = ()
    fallback_prefixes: tuple[str, ...] = ()

    def contract_map(self) -> dict[str, Contract]:
        return {contract.id: contract for contract in self.contracts}

    def test_map(self) -> dict[str, TestDefinition]:
        return {test.id: test for test in self.tests}

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "project": self.project,
            "contracts": [contract.to_dict() for contract in self.contracts],
            "tests": [test.to_dict() for test in self.tests],
            "manifest_hash": self.manifest_hash,
        }
        if self.fallback_globs:
            data["fallback_globs"] = list(self.fallback_globs)
        if self.fallback_prefixes:
            data["fallback_prefixes"] = list(self.fallback_prefixes)
        return data


@dataclass(frozen=True)
class KnownFailureRule:
    test_id: str
    issue: str
    baseline_sha: str = ""
    expires: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "issue": self.issue,
            "baseline_sha": self.baseline_sha,
            "expires": self.expires,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Policy:
    schema_version: int
    name: str
    tier: str
    require_clean_tree: bool
    allow_known_failures: bool
    require_release_eligible: bool
    required_tiers: tuple[str, ...]
    required_tags: tuple[str, ...]
    known_failures: tuple[KnownFailureRule, ...]
    global_budget_seconds: float
    policy_hash: str
    source_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "tier": self.tier,
            "require_clean_tree": self.require_clean_tree,
            "allow_known_failures": self.allow_known_failures,
            "require_release_eligible": self.require_release_eligible,
            "required_tiers": list(self.required_tiers),
            "required_tags": list(self.required_tags),
            "known_failures": [rule.to_dict() for rule in self.known_failures],
            "global_budget_seconds": self.global_budget_seconds,
            "policy_hash": self.policy_hash,
        }


@dataclass(frozen=True)
class PlannedTest:
    test: TestDefinition
    required: bool
    selection_reason: str
    matched_changed_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "test": self.test.to_dict(),
            "required": self.required,
            "selection_reason": self.selection_reason,
        }
        if self.matched_changed_files:
            data["matched_changed_files"] = list(self.matched_changed_files)
        return data


@dataclass(frozen=True)
class ExcludedTest:
    test_id: str
    tier: str
    reason: str
    tags: tuple[str, ...] = ()
    exclusion_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        # Optional fields are omitted when empty so plans hashed before they
        # existed still recompute to their original plan_hash.
        data: dict[str, Any] = {
            "test_id": self.test_id,
            "tier": self.tier,
            "reason": self.reason,
        }
        if self.tags:
            data["tags"] = list(self.tags)
        if self.exclusion_reason:
            data["exclusion_reason"] = self.exclusion_reason
        return data


@dataclass(frozen=True)
class RunPlan:
    schema_version: int
    project: str
    tier: str
    baseline_sha: str
    candidate_sha: str
    manifest_hash: str
    policy_hash: str
    fallback_reason: str
    selected: tuple[PlannedTest, ...]
    excluded: tuple[ExcludedTest, ...]
    plan_hash: str
    created_at: str
    global_budget_seconds: float
    impact_summary: dict[str, Any] = field(default_factory=dict)

    def payload_without_hash(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "project": self.project,
            "tier": self.tier,
            "baseline_sha": self.baseline_sha,
            "candidate_sha": self.candidate_sha,
            "manifest_hash": self.manifest_hash,
            "policy_hash": self.policy_hash,
            "fallback_reason": self.fallback_reason,
            "selected": [item.to_dict() for item in self.selected],
            "excluded": [item.to_dict() for item in self.excluded],
            "created_at": self.created_at,
            "global_budget_seconds": self.global_budget_seconds,
        }
        if self.impact_summary:
            data["impact_summary"] = self.impact_summary
        return data

    def to_dict(self) -> dict[str, Any]:
        data = self.payload_without_hash()
        data["plan_hash"] = self.plan_hash
        return data


@dataclass(frozen=True)
class EnvironmentSnapshot:
    head_sha: str
    branch: str
    tree_dirty: bool
    dirty_files: tuple[str, ...]
    diff_hash: str
    platform_name: str
    machine_arch: str
    python_version: str
    testtube_version: str
    capabilities: tuple[str, ...]
    is_git_repo: bool
    tool_versions: dict[str, str] = field(default_factory=dict)
    git_status_ok: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "head_sha": self.head_sha,
            "branch": self.branch,
            "tree_dirty": self.tree_dirty,
            "dirty_files": list(self.dirty_files),
            "diff_hash": self.diff_hash,
            "platform": self.platform_name,
            "arch": self.machine_arch,
            "python_version": self.python_version,
            "testtube_version": self.testtube_version,
            "capabilities": list(self.capabilities),
            "is_git_repo": self.is_git_repo,
            "git_status_ok": self.git_status_ok,
            "tool_versions": dict(self.tool_versions),
        }


@dataclass(frozen=True)
class DiscoveryItem:
    test_id: str
    adapter: str
    found: bool
    matched_targets: tuple[str, ...]
    missing_capabilities: tuple[str, ...]
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "adapter": self.adapter,
            "found": self.found,
            "matched_targets": list(self.matched_targets),
            "missing_capabilities": list(self.missing_capabilities),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class DiscoveryReport:
    schema_version: int
    project: str
    manifest_hash: str
    items: tuple[DiscoveryItem, ...]
    errors: tuple[str, ...]
    ok: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project": self.project,
            "manifest_hash": self.manifest_hash,
            "ok": self.ok,
            "errors": list(self.errors),
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True)
class TestExecutionResult:
    test_id: str
    contracts: tuple[str, ...]
    adapter: str
    required: bool
    status: TestStatus
    exit_code: int | None
    duration_seconds: float
    executed_cases: int
    passed_cases: int
    failed_cases: int
    skipped_cases: int
    command: tuple[str, ...]
    cwd: str
    stdout_log: str = ""
    stderr_log: str = ""
    native_report: str = ""
    summary: str = ""
    reason: str = ""
    matched_targets: tuple[str, ...] = ()
    truncated_logs: bool = False
    timed_out: bool = False
    signal_number: int | None = None
    artifact_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "contracts": list(self.contracts),
            "adapter": self.adapter,
            "required": self.required,
            "status": self.status.value,
            "exit_code": self.exit_code,
            "duration_seconds": round(self.duration_seconds, 6),
            "executed_cases": self.executed_cases,
            "passed_cases": self.passed_cases,
            "failed_cases": self.failed_cases,
            "skipped_cases": self.skipped_cases,
            "command": list(self.command),
            "cwd": self.cwd,
            "stdout_log": self.stdout_log,
            "stderr_log": self.stderr_log,
            "native_report": self.native_report,
            "summary": self.summary,
            "reason": self.reason,
            "matched_targets": list(self.matched_targets),
            "truncated_logs": self.truncated_logs,
            "timed_out": self.timed_out,
            "signal_number": self.signal_number,
            "artifact_paths": list(self.artifact_paths),
        }


@dataclass(frozen=True)
class RunResults:
    schema_version: int
    run_id: str
    project: str
    tier: str
    baseline_sha: str
    candidate_sha: str
    manifest_hash: str
    policy_hash: str
    plan_hash: str
    started_at: str
    finished_at: str
    snapshot_changed: bool
    pre_env: EnvironmentSnapshot
    post_env: EnvironmentSnapshot
    results: tuple[TestExecutionResult, ...]
    build_dir: str = ""
    build_config: str = ""
    artifact_hash: str = ""
    runner_errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "project": self.project,
            "tier": self.tier,
            "baseline_sha": self.baseline_sha,
            "candidate_sha": self.candidate_sha,
            "manifest_hash": self.manifest_hash,
            "policy_hash": self.policy_hash,
            "plan_hash": self.plan_hash,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "snapshot_changed": self.snapshot_changed,
            "build_dir": self.build_dir,
            "build_config": self.build_config,
            "artifact_hash": self.artifact_hash,
            "pre_env": self.pre_env.to_dict(),
            "post_env": self.post_env.to_dict(),
            "runner_errors": list(self.runner_errors),
            "results": [item.to_dict() for item in self.results],
        }


@dataclass(frozen=True)
class VerificationReceipt:
    schema_version: int
    run_id: str
    project: str
    tier: str
    baseline_sha: str
    candidate_sha: str
    manifest_hash: str
    policy_hash: str
    plan_hash: str
    artifact_hash: str
    gate: GateState
    release_eligible: bool
    tree_dirty: bool
    snapshot_changed: bool
    counts: dict[str, int]
    failures: tuple[dict[str, Any], ...]
    known_failures: tuple[dict[str, Any], ...]
    skips: tuple[dict[str, Any], ...]
    integrity_errors: tuple[str, ...]
    unverified_scope: tuple[str, ...]
    test_outcomes: tuple[dict[str, Any], ...]
    environment: dict[str, Any]
    started_at: str
    finished_at: str
    verified_at: str
    testtube_version: str
    impact_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "project": self.project,
            "tier": self.tier,
            "baseline_sha": self.baseline_sha,
            "candidate_sha": self.candidate_sha,
            "manifest_hash": self.manifest_hash,
            "policy_hash": self.policy_hash,
            "plan_hash": self.plan_hash,
            "artifact_hash": self.artifact_hash,
            "gate": self.gate.value,
            "release_eligible": self.release_eligible,
            "tree_dirty": self.tree_dirty,
            "snapshot_changed": self.snapshot_changed,
            "counts": dict(self.counts),
            "failures": list(self.failures),
            "known_failures": list(self.known_failures),
            "skips": list(self.skips),
            "integrity_errors": list(self.integrity_errors),
            "unverified_scope": list(self.unverified_scope),
            "test_outcomes": list(self.test_outcomes),
            "environment": dict(self.environment),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "verified_at": self.verified_at,
            "testtube_version": self.testtube_version,
        }
        if self.impact_summary:
            data["impact_summary"] = self.impact_summary
        return data
