"""Fail-closed gate evaluator producing deterministic VerificationReceipts."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from testtube import __version__
from testtube.constants import (
    DISQUALIFYING_FAIL_STATUSES,
    INCOMPLETE_STATUSES,
    SCHEMA_VERSION,
    GateState,
    TestStatus,
    redact_text,
)
from testtube.contracts import ValidationError, canonical_sha256, load_json_object, parse_plan
from testtube.core.artifacts import utc_now_iso
from testtube.models import Policy, RunPlan, VerificationReceipt
from testtube.verify.policy import find_active_known_failure


def _check_plan_and_results_integrity(
    plan: RunPlan,
    raw_results: dict[str, Any],
    policy: Policy,
) -> tuple[list[str], list[dict[str, Any]]]:
    errors: list[str] = []

    recomputed = canonical_sha256(plan.payload_without_hash())
    if recomputed != plan.plan_hash:
        errors.append(f"Plan hash tampering detected: expected {plan.plan_hash}, got {recomputed}")

    if raw_results.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"Results schema_version mismatch: got {raw_results.get('schema_version')!r}")
    if raw_results.get("plan_hash") != plan.plan_hash:
        errors.append(
            f"Results plan_hash mismatch: plan={plan.plan_hash}, results={raw_results.get('plan_hash')!r}"
        )
    if raw_results.get("manifest_hash") != plan.manifest_hash:
        errors.append(
            f"Results manifest_hash mismatch: plan={plan.manifest_hash}, results={raw_results.get('manifest_hash')!r}"
        )
    if raw_results.get("candidate_sha") != plan.candidate_sha:
        errors.append(
            f"Results candidate_sha mismatch: plan={plan.candidate_sha}, results={raw_results.get('candidate_sha')!r}"
        )
    if plan.policy_hash and plan.policy_hash != policy.policy_hash:
        errors.append(
            f"Policy hash differs from frozen plan: plan={plan.policy_hash}, policy={policy.policy_hash}"
        )

    for err in raw_results.get("runner_errors", []) or []:
        errors.append(f"Runner error: {err}")

    if raw_results.get("snapshot_changed") is True:
        errors.append("Working tree snapshot changed during test execution")

    entries = raw_results.get("results")
    if not isinstance(entries, list):
        errors.append("Results payload missing 'results' list")
        return errors, []

    seen_ids: set[str] = set()
    validated_entries: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            errors.append("Malformed result entry (expected object)")
            continue
        test_id = entry.get("test_id")
        if not isinstance(test_id, str) or not test_id:
            errors.append("Result entry missing valid 'test_id'")
            continue
        if test_id in seen_ids:
            errors.append(f"Duplicate result entry for test_id {test_id!r}")
            continue
        seen_ids.add(test_id)
        try:
            TestStatus(entry.get("status"))
        except ValueError:
            errors.append(f"Unknown test status for {test_id!r}: {entry.get('status')!r}")
            continue
        validated_entries.append(entry)

    required_ids = [item.test.id for item in plan.selected if item.required]
    if not required_ids:
        errors.append("Plan selected zero required tests")
    for req_id in required_ids:
        if req_id not in seen_ids:
            errors.append(f"Missing result for required test {req_id!r}")

    return errors, validated_entries


def evaluate_run(
    plan: RunPlan,
    raw_results: dict[str, Any],
    policy: Policy,
    today: date | None = None,
) -> VerificationReceipt:
    """Evaluate normalized run results against a frozen RunPlan and Policy."""
    integrity_errors, entries = _check_plan_and_results_integrity(plan, raw_results, policy)

    pre_env = raw_results.get("pre_env") if isinstance(raw_results.get("pre_env"), dict) else {}
    tree_dirty = bool(pre_env.get("tree_dirty", False))
    snapshot_changed = bool(raw_results.get("snapshot_changed", False))

    required_map = {item.test.id: item.required for item in plan.selected}
    counts: dict[str, int] = {
        "pass": 0,
        "fail": 0,
        "known_fail": 0,
        "error": 0,
        "timeout": 0,
        "crash": 0,
        "skipped": 0,
        "not_run": 0,
        "flaky": 0,
    }
    failures: list[dict[str, Any]] = []
    known_failures: list[dict[str, Any]] = []
    skips: list[dict[str, Any]] = []
    unverified_scope: list[str] = []
    test_outcomes: list[dict[str, Any]] = []

    has_required_fail = False
    has_required_incomplete = False
    has_required_known_fail = False

    for entry in sorted(entries, key=lambda item: str(item.get("test_id", ""))):
        test_id = str(entry["test_id"])
        raw_status = TestStatus(entry["status"])
        is_required = required_map.get(test_id, bool(entry.get("required", True)))
        effective_status = raw_status
        known_rule = None

        if raw_status is TestStatus.FAIL:
            known_rule = find_active_known_failure(policy, test_id, today=today)
            if known_rule is not None:
                effective_status = TestStatus.KNOWN_FAIL

        counts[effective_status.value.lower()] = counts.get(effective_status.value.lower(), 0) + 1

        outcome_record: dict[str, Any] = {
            "test_id": test_id,
            "contracts": list(entry.get("contracts", [])),
            "required": is_required,
            "status": effective_status.value,
            "raw_status": raw_status.value,
            "executed_cases": int(entry.get("executed_cases", 0)),
            "passed_cases": int(entry.get("passed_cases", 0)),
            "failed_cases": int(entry.get("failed_cases", 0)),
            "skipped_cases": int(entry.get("skipped_cases", 0)),
            "duration_seconds": float(entry.get("duration_seconds", 0.0)),
            "reason": redact_text(str(entry.get("reason", ""))),
            "stdout_log": str(entry.get("stdout_log", "")),
            "stderr_log": str(entry.get("stderr_log", "")),
            "native_report": str(entry.get("native_report", "")),
            "matched_targets": list(entry.get("matched_targets", [])),
        }
        test_outcomes.append(outcome_record)

        if effective_status is TestStatus.KNOWN_FAIL and known_rule is not None:
            known_failures.append(
                {
                    "test_id": test_id,
                    "contracts": outcome_record["contracts"],
                    "raw_status": raw_status.value,
                    "issue": known_rule.issue,
                    "expires": known_rule.expires,
                    "reason": known_rule.reason or outcome_record["reason"],
                    "evidence": outcome_record["stderr_log"] or outcome_record["stdout_log"],
                }
            )
            unverified_scope.append(f"{test_id}: known baseline failure ({known_rule.issue})")
            if is_required:
                has_required_known_fail = True
        elif effective_status in DISQUALIFYING_FAIL_STATUSES:
            failures.append(
                {
                    "test_id": test_id,
                    "contracts": outcome_record["contracts"],
                    "status": effective_status.value,
                    "reason": outcome_record["reason"],
                    "summary": redact_text(str(entry.get("summary", ""))[:1024]),
                    "evidence": outcome_record["stderr_log"] or outcome_record["stdout_log"],
                }
            )
            if is_required:
                has_required_fail = True
        elif effective_status in INCOMPLETE_STATUSES:
            skips.append(
                {
                    "test_id": test_id,
                    "status": effective_status.value,
                    "required": is_required,
                    "reason": outcome_record["reason"],
                }
            )
            unverified_scope.append(f"{test_id}: {effective_status.value} ({outcome_record['reason']})")
            if is_required:
                has_required_incomplete = True

    for excl in plan.excluded:
        unverified_scope.append(f"{excl.test_id}: excluded ({excl.reason})")

    clean_tree_violation = tree_dirty and (policy.require_clean_tree or policy.require_release_eligible)
    if clean_tree_violation:
        integrity_errors.append("Dirty working tree violates clean-tree / release policy")

    if has_required_fail:
        gate = GateState.FAIL
        release_eligible = False
    elif integrity_errors or has_required_incomplete:
        gate = GateState.INCONCLUSIVE
        release_eligible = False
    elif has_required_known_fail:
        if policy.allow_known_failures and not policy.require_release_eligible:
            gate = GateState.DEV_EXCEPTION
        else:
            gate = GateState.FAIL
        release_eligible = False
    else:
        gate = GateState.PASS
        release_eligible = (not tree_dirty) and (not snapshot_changed)

    return VerificationReceipt(
        schema_version=SCHEMA_VERSION,
        run_id=str(raw_results.get("run_id", "unknown")),
        project=plan.project,
        tier=plan.tier,
        baseline_sha=plan.baseline_sha,
        candidate_sha=plan.candidate_sha,
        manifest_hash=plan.manifest_hash,
        policy_hash=policy.policy_hash,
        plan_hash=plan.plan_hash,
        artifact_hash=str(raw_results.get("artifact_hash", "")),
        gate=gate,
        release_eligible=release_eligible,
        tree_dirty=tree_dirty,
        snapshot_changed=snapshot_changed,
        counts=counts,
        failures=tuple(failures),
        known_failures=tuple(known_failures),
        skips=tuple(skips),
        integrity_errors=tuple(integrity_errors),
        unverified_scope=tuple(unverified_scope),
        test_outcomes=tuple(test_outcomes),
        environment=dict(pre_env),
        started_at=str(raw_results.get("started_at", "")),
        finished_at=str(raw_results.get("finished_at", "")),
        verified_at=utc_now_iso(),
        testtube_version=__version__,
    )


def evaluate_run_directory(run_dir: Path, policy: Policy, today: date | None = None) -> VerificationReceipt:
    resolved = run_dir.resolve()
    plan_path = resolved / "plan.json"
    results_path = resolved / "results.json"
    if not plan_path.is_file():
        raise ValidationError(f"Run directory missing plan.json: {resolved}")
    if not results_path.is_file():
        raise ValidationError(f"Run directory missing results.json: {resolved}")
    plan = parse_plan(load_json_object(plan_path))
    raw_results = load_json_object(results_path)
    return evaluate_run(plan, raw_results, policy, today=today)
