"""Deterministic run planning for TestTube manifests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from testtube.adapt.git_diff import GitDiffResult, collect_git_diff
from testtube.adapt.impact import ImpactResult, MANDATORY_TAGS, analyze_impact
from testtube.constants import DEFAULT_GLOBAL_BUDGET_SECONDS, SCHEMA_VERSION, TIER_PRIORITY
from testtube.contracts import canonical_sha256
from testtube.core.artifacts import utc_now_iso
from testtube.models import ExcludedTest, Manifest, PlannedTest, Policy, RunPlan, TestDefinition

DEFAULT_STATIC_FALLBACK_REASON = "v0.1 static tier plan (git-diff impact selection scheduled for v0.2)"


def _tier_rank(tier: str) -> int:
    return TIER_PRIORITY.get(tier, 99)


def _selected_for_tier(test_def: TestDefinition, target_tier: str, policy: Policy | None) -> tuple[bool, bool, str]:
    if not test_def.enabled:
        return False, False, "test disabled in manifest"
    # Policy mandates are computed first so ordinary tier selection can never
    # return early with required=false for a policy-required tier or tag.
    if policy is not None:
        if any(tag in policy.required_tags for tag in test_def.tags):
            return True, True, f"matches policy required tag in {policy.name}"
        if test_def.tier in policy.required_tiers:
            return True, True, f"tier '{test_def.tier}' required by policy '{policy.name}'"
    if target_tier == "all":
        return True, test_def.required, "included in full-suite tier 'all'"
    if test_def.tier == target_tier:
        return True, test_def.required, f"assigned to tier '{target_tier}'"
    if target_tier in TIER_PRIORITY and test_def.tier in TIER_PRIORITY:
        if TIER_PRIORITY[test_def.tier] <= TIER_PRIORITY[target_tier]:
            return True, test_def.required, f"tier '{test_def.tier}' included in '{target_tier}'"
    return False, False, f"tier '{test_def.tier}' outside target tier '{target_tier}'"


def _mandatory_reason(test_def: TestDefinition, policy: Policy | None) -> tuple[bool, str]:
    """Return whether a test is mandatory and the policy/tag rule retaining it."""
    reasons: list[str] = []
    if policy is not None:
        if any(tag in policy.required_tags for tag in test_def.tags):
            reasons.append(f"matches policy required tag in {policy.name}")
        if test_def.tier in policy.required_tiers:
            reasons.append(f"tier '{test_def.tier}' required by policy '{policy.name}'")
    for tag in MANDATORY_TAGS:
        if tag in test_def.tags:
            reasons.append(f"mandatory test tagged '{tag}'")
    if test_def.tier == "smoke" and "smoke" not in test_def.tags:
        reasons.append("mandatory smoke tier")
    if not reasons:
        return False, ""
    return True, "; ".join(reasons)


def _build_impact_selection(
    manifest: Manifest,
    tier: str,
    policy: Policy | None,
    impact: ImpactResult,
) -> tuple[list[PlannedTest], list[ExcludedTest]]:
    selected: list[PlannedTest] = []
    excluded: list[ExcludedTest] = []
    ordered_tests = sorted(manifest.tests, key=lambda item: (_tier_rank(item.tier), item.id))

    if impact.fallback_reason:
        for test_def in ordered_tests:
            if not test_def.enabled:
                reason = "test disabled in manifest"
                excluded.append(
                    ExcludedTest(
                        test_id=test_def.id,
                        tier=test_def.tier,
                        reason=reason,
                        tags=test_def.tags,
                        exclusion_reason=reason,
                    )
                )
                continue
            mandated, mandate_reason = _mandatory_reason(test_def, policy)
            reason = f"full-suite fallback: {impact.fallback_reason}"
            if mandate_reason:
                reason = f"{reason} ({mandate_reason})"
            selected.append(
                PlannedTest(
                    test=test_def,
                    required=True if mandated else test_def.required,
                    selection_reason=reason,
                )
            )
        return selected, excluded

    changed_description = (
        ", ".join(impact.changed_files) if impact.changed_files else "no changed files"
    )
    for test_def in ordered_tests:
        if not test_def.enabled:
            reason = "test disabled in manifest"
            excluded.append(
                ExcludedTest(
                    test_id=test_def.id,
                    tier=test_def.tier,
                    reason=reason,
                    tags=test_def.tags,
                    exclusion_reason=reason,
                )
            )
            continue

        matched = impact.matched_for(test_def.id)
        mandated, mandate_reason = _mandatory_reason(test_def, policy)
        if matched:
            reason = f"changed file(s) match declared paths: {', '.join(matched)}"
            if mandate_reason:
                reason = f"{reason}; {mandate_reason}"
            selected.append(
                PlannedTest(
                    test=test_def,
                    required=True if mandated else test_def.required,
                    selection_reason=reason,
                    matched_changed_files=matched,
                )
            )
            continue
        if mandated:
            selected.append(
                PlannedTest(
                    test=test_def,
                    required=True,
                    selection_reason=f"mandatory retention: {mandate_reason}",
                )
            )
            continue
        declared = ", ".join(test_def.paths) if test_def.paths else "none"
        reason = (
            f"no changed file matches declared paths [{declared}] "
            f"(changed: {changed_description}); not required by policy or smoke/critical tags"
        )
        excluded.append(
            ExcludedTest(
                test_id=test_def.id,
                tier=test_def.tier,
                reason=reason,
                tags=test_def.tags,
                exclusion_reason=reason,
            )
        )
    return selected, excluded


def build_plan(
    manifest: Manifest,
    tier: str = "pr",
    baseline_sha: str = "unknown",
    candidate_sha: str = "unknown",
    policy: Policy | None = None,
    fallback_reason: str = DEFAULT_STATIC_FALLBACK_REASON,
    *,
    project_root: Path | str | None = None,
    base: str | None = None,
    head: str | None = None,
    manifest_path: str | Path | None = None,
    policy_path: str | Path | None = None,
    git_diff: GitDiffResult | None = None,
    impact: ImpactResult | None = None,
) -> RunPlan:
    """Create a deterministic, hashed RunPlan from a manifest and target tier.

    When ``base`` or ``head`` is supplied (or a precomputed diff/impact is
    passed), change-aware impact analysis selects affected tests, retains
    mandatory coverage, and conservatively falls back to the full enabled
    suite with an explicit ``fallback_reason`` on any unsafe condition.
    """
    impact_summary: dict[str, Any] = {}
    impact_requested = impact is not None or git_diff is not None or base is not None or head is not None

    if impact_requested:
        root: Path | None = None
        if project_root is not None:
            root = Path(project_root).resolve()
        elif manifest.source_path:
            root = Path(manifest.source_path).resolve().parent
        elif manifest_path:
            candidate = Path(str(manifest_path))
            root = candidate.resolve().parent if candidate.is_absolute() else None

        if impact is None:
            if git_diff is None:
                if root is None:
                    git_diff = GitDiffResult(
                        ok=False,
                        base_ref=base or "HEAD",
                        head_ref=head or "HEAD",
                        base_sha="",
                        head_sha="",
                        comparison_method="unavailable: missing project root for git diff",
                        error="missing project root for git diff",
                    )
                else:
                    git_diff = collect_git_diff(root, base=base, head=head)
            impact = analyze_impact(
                manifest,
                git_diff,
                policy=policy,
                manifest_path=manifest_path or manifest.source_path or None,
                policy_path=policy_path or (policy.source_path if policy else None),
                project_root=root,
            )

        if impact.diff.base_sha:
            baseline_sha = impact.diff.base_sha
        if impact.diff.head_sha:
            candidate_sha = impact.diff.head_sha
        fallback_reason = impact.fallback_reason
        impact_summary = impact.summary()
        selected, excluded = _build_impact_selection(manifest, tier, policy, impact)
    else:
        selected = []
        excluded = []
        ordered_tests = sorted(manifest.tests, key=lambda item: (_tier_rank(item.tier), item.id))
        for test_def in ordered_tests:
            include, is_required, reason = _selected_for_tier(test_def, tier, policy)
            if include:
                selected.append(PlannedTest(test=test_def, required=is_required, selection_reason=reason))
            else:
                excluded.append(
                    ExcludedTest(
                        test_id=test_def.id,
                        tier=test_def.tier,
                        reason=reason,
                        tags=test_def.tags,
                    )
                )

    global_budget = policy.global_budget_seconds if policy else DEFAULT_GLOBAL_BUDGET_SECONDS
    policy_hash = policy.policy_hash if policy else ""
    created_at = utc_now_iso()

    draft = RunPlan(
        schema_version=SCHEMA_VERSION,
        project=manifest.project,
        tier=tier,
        baseline_sha=baseline_sha,
        candidate_sha=candidate_sha,
        manifest_hash=manifest.manifest_hash,
        policy_hash=policy_hash,
        fallback_reason=fallback_reason,
        selected=tuple(selected),
        excluded=tuple(excluded),
        plan_hash="",
        created_at=created_at,
        global_budget_seconds=global_budget,
        impact_summary=impact_summary,
    )
    plan_hash = canonical_sha256(draft.payload_without_hash())
    return RunPlan(
        schema_version=draft.schema_version,
        project=draft.project,
        tier=draft.tier,
        baseline_sha=draft.baseline_sha,
        candidate_sha=draft.candidate_sha,
        manifest_hash=draft.manifest_hash,
        policy_hash=draft.policy_hash,
        fallback_reason=draft.fallback_reason,
        selected=draft.selected,
        excluded=draft.excluded,
        plan_hash=plan_hash,
        created_at=draft.created_at,
        global_budget_seconds=draft.global_budget_seconds,
        impact_summary=draft.impact_summary,
    )


def explain_test(plan: RunPlan, test_id: str) -> dict[str, object] | None:
    """Return structured rationale explaining why test_id is selected or excluded."""
    summary = plan.impact_summary if isinstance(plan.impact_summary, dict) else {}
    changed_files = list(summary.get("changed_files", []) or [])
    coverage_gaps = list(summary.get("coverage_gaps", []) or [])
    for item in plan.selected:
        if item.test.id == test_id:
            explanation: dict[str, object] = {
                "test_id": test_id,
                "decision": "selected",
                "required": item.required,
                "tier": item.test.tier,
                "adapter": item.test.adapter.value,
                "contracts": list(item.test.contracts),
                "required_capabilities": list(item.test.required_capabilities),
                "timeout_seconds": item.test.timeout_seconds,
                "native_selector": item.test.native_selector,
                "command": list(item.test.command),
                "reason": item.selection_reason,
                "selection_reason": item.selection_reason,
                "fallback_reason": plan.fallback_reason,
                "matched_changed_files": list(item.matched_changed_files),
            }
            if summary:
                explanation["changed_files"] = changed_files
                explanation["coverage_gaps"] = coverage_gaps
                explanation["impact_fallback_reason"] = summary.get("fallback_reason", plan.fallback_reason)
                explanation["comparison_method"] = summary.get("comparison_method", "")
            return explanation
    for item in plan.excluded:
        if item.test_id == test_id:
            reason = item.reason
            explanation = {
                "test_id": test_id,
                "decision": "excluded",
                "tier": item.tier,
                "reason": reason,
                "exclusion_reason": item.exclusion_reason or reason,
                "fallback_reason": plan.fallback_reason,
                "matched_changed_files": [],
            }
            if summary:
                explanation["changed_files"] = changed_files
                explanation["coverage_gaps"] = coverage_gaps
                explanation["impact_fallback_reason"] = summary.get("fallback_reason", plan.fallback_reason)
                explanation["comparison_method"] = summary.get("comparison_method", "")
            return explanation
    return None
