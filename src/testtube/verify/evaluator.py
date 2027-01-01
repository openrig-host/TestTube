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


def _check_policy_binding_and_coverage(plan: RunPlan, policy: Policy) -> list[str]:
    """Verify the plan is bound to the policy and independently satisfies its mandates.

    The evaluator never trusts the planner: mandatory coverage is re-derived from
    the plan's own recorded test definitions and exclusion entries.
    """
    errors: list[str] = []
    mandates = bool(policy.required_tiers or policy.required_tags or policy.require_release_eligible)
    if plan.policy_hash:
        if plan.policy_hash != policy.policy_hash:
            errors.append(
                f"Policy hash differs from frozen plan: plan={plan.policy_hash}, policy={policy.policy_hash}"
            )
    elif mandates:
        errors.append(
            f"Plan is not bound to any policy, but policy {policy.name!r} declares mandatory "
            "requirements (required_tiers/required_tags/require_release_eligible); "
            "rebuild the plan with this policy before verifying"
        )

    for item in plan.selected:
        test = item.test
        mandated = test.tier in policy.required_tiers or any(
            tag in policy.required_tags for tag in test.tags
        )
        if mandated and not item.required:
            errors.append(
                f"Plan marks policy-mandated test {test.id!r} as not required "
                f"(tier {test.tier!r}, tags {list(test.tags)})"
            )
    for excl in plan.excluded:
        if excl.tier in policy.required_tiers:
            errors.append(
                f"Plan excludes test {excl.test_id!r} from policy-required tier {excl.tier!r}"
            )
        missing_tags = sorted(set(excl.tags) & set(policy.required_tags))
        if missing_tags:
            errors.append(
                f"Plan excludes test {excl.test_id!r} carrying policy-required tag(s) {missing_tags}"
            )
    return errors


def _entry_case_count(entry: dict[str, Any], key: str, test_id: str, errors: list[str]) -> int:
    value = entry.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        errors.append(f"Invalid {key} for {test_id!r}: {value!r}")
        return 0
    return value


def _check_entry_evidence(entry: dict[str, Any], test_id: str, status: TestStatus) -> list[str]:
    """Reject result evidence whose status contradicts its own counts and exit code."""
    errors: list[str] = []
    executed = _entry_case_count(entry, "executed_cases", test_id, errors)
    passed = _entry_case_count(entry, "passed_cases", test_id, errors)
    failed = _entry_case_count(entry, "failed_cases", test_id, errors)
    _entry_case_count(entry, "skipped_cases", test_id, errors)

    exit_code = entry.get("exit_code")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
        errors.append(f"Invalid exit_code for {test_id!r}: {exit_code!r}")
        exit_code = None

    if passed > executed:
        errors.append(
            f"Inconsistent case counts for {test_id!r}: passed_cases {passed} exceeds executed_cases {executed}"
        )

    if status is TestStatus.KNOWN_FAIL:
        errors.append(
            f"Raw KNOWN_FAIL status for {test_id!r} is not valid evidence; "
            "KNOWN_FAIL is derived exclusively during policy evaluation"
        )
    elif status is TestStatus.PASS:
        problems: list[str] = []
        if exit_code != 0:
            problems.append(f"exit_code={exit_code!r}")
        if executed < 1:
            problems.append("zero executed_cases")
        if passed < 1:
            problems.append("zero passed_cases")
        if failed != 0:
            problems.append(f"failed_cases={failed}")
        if problems:
            errors.append(f"Inconsistent PASS evidence for {test_id!r}: " + ", ".join(problems))
    elif status in DISQUALIFYING_FAIL_STATUSES:
        nonzero_exit = isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0
        if failed < 1 and not nonzero_exit:
            errors.append(
                f"Inconsistent {status.value} evidence for {test_id!r}: "
                "no failed cases and no nonzero exit code"
            )
    return errors


def _safe_int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _safe_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _check_plan_and_results_integrity(
    plan: RunPlan,
    raw_results: dict[str, Any],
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
            status = TestStatus(entry.get("status"))
        except ValueError:
            errors.append(f"Unknown test status for {test_id!r}: {entry.get('status')!r}")
            continue
        errors.extend(_check_entry_evidence(entry, test_id, status))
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
    integrity_errors, entries = _check_plan_and_results_integrity(plan, raw_results)
    integrity_errors.extend(_check_policy_binding_and_coverage(plan, policy))

    pre_env = raw_results.get("pre_env") if isinstance(raw_results.get("pre_env"), dict) else {}
    post_env = raw_results.get("post_env") if isinstance(raw_results.get("post_env"), dict) else {}
    tree_dirty = bool(pre_env.get("tree_dirty", False) or post_env.get("tree_dirty", False))
    require_clean_tree = policy.require_clean_tree or policy.require_release_eligible
    missing_git_status = [
        phase
        for phase, env in (("before", pre_env), ("after", post_env))
        if env.get("git_status_ok") is not True
    ]
    snapshot_changed = bool(raw_results.get("snapshot_changed", False))
    is_git_repo = bool(pre_env.get("is_git_repo", False))
    head_sha = str(pre_env.get("head_sha", ""))
    provenance_ok = is_git_repo and head_sha not in ("", "unknown")
    candidate_known = plan.candidate_sha not in ("", "unknown")

    if require_clean_tree and not provenance_ok:
        integrity_errors.append(
            "Clean-tree/release policy cannot be evaluated: no git source provenance "
            "(project is not a git repository or HEAD is unresolvable)"
        )
    if require_clean_tree and missing_git_status:
        integrity_errors.append(
            "Clean-tree/release policy requires a successful git status check "
            f"before and after execution (missing evidence: {', '.join(missing_git_status)})"
        )
    if policy.require_release_eligible and not candidate_known:
        integrity_errors.append(
            f"Release policy requires an established candidate SHA; plan candidate_sha is {plan.candidate_sha!r}"
        )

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
            known_rule = find_active_known_failure(
                policy, test_id, today=today, baseline_sha=plan.baseline_sha
            )
            if known_rule is not None:
                effective_status = TestStatus.KNOWN_FAIL

        counts[effective_status.value.lower()] = counts.get(effective_status.value.lower(), 0) + 1

        outcome_record: dict[str, Any] = {
            "test_id": test_id,
            "contracts": list(entry.get("contracts", [])),
            "required": is_required,
            "status": effective_status.value,
            "raw_status": raw_status.value,
            "executed_cases": _safe_int(entry.get("executed_cases")),
            "passed_cases": _safe_int(entry.get("passed_cases")),
            "failed_cases": _safe_int(entry.get("failed_cases")),
            "skipped_cases": _safe_int(entry.get("skipped_cases")),
            "duration_seconds": _safe_float(entry.get("duration_seconds")),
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

    if tree_dirty and require_clean_tree:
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
        release_eligible = (
            not tree_dirty
            and not snapshot_changed
            and not missing_git_status
            and provenance_ok
            and candidate_known
        )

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
        impact_summary=dict(plan.impact_summary) if isinstance(plan.impact_summary, dict) else {},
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
