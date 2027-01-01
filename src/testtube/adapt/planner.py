"""Deterministic run planning for TestTube manifests."""

from __future__ import annotations

from testtube.constants import DEFAULT_GLOBAL_BUDGET_SECONDS, SCHEMA_VERSION, TIER_PRIORITY
from testtube.contracts import canonical_sha256
from testtube.core.artifacts import utc_now_iso
from testtube.models import ExcludedTest, Manifest, PlannedTest, Policy, RunPlan, TestDefinition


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


def build_plan(
    manifest: Manifest,
    tier: str = "pr",
    baseline_sha: str = "unknown",
    candidate_sha: str = "unknown",
    policy: Policy | None = None,
    fallback_reason: str = "v0.1 static tier plan (git-diff impact selection scheduled for v0.2)",
) -> RunPlan:
    """Create a deterministic, hashed RunPlan from a manifest and target tier."""
    selected: list[PlannedTest] = []
    excluded: list[ExcludedTest] = []

    ordered_tests = sorted(manifest.tests, key=lambda item: (_tier_rank(item.tier), item.id))
    for test_def in ordered_tests:
        include, is_required, reason = _selected_for_tier(test_def, tier, policy)
        if include:
            selected.append(PlannedTest(test=test_def, required=is_required, selection_reason=reason))
        else:
            excluded.append(
                ExcludedTest(test_id=test_def.id, tier=test_def.tier, reason=reason, tags=test_def.tags)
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
    )


def explain_test(plan: RunPlan, test_id: str) -> dict[str, object] | None:
    """Return structured rationale explaining why test_id is selected or excluded."""
    for item in plan.selected:
        if item.test.id == test_id:
            return {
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
                "fallback_reason": plan.fallback_reason,
            }
    for item in plan.excluded:
        if item.test_id == test_id:
            return {
                "test_id": test_id,
                "decision": "excluded",
                "tier": item.tier,
                "reason": item.reason,
                "fallback_reason": plan.fallback_reason,
            }
    return None
