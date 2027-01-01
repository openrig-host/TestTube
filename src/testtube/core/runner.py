"""Deterministic execution engine for frozen TestTube run plans."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from testtube.constants import SCHEMA_VERSION, AdapterKind, TestStatus
from testtube.contracts import canonical_sha256
from testtube.core.adapters.base import AdapterContext, TestAdapter
from testtube.core.artifacts import RunArtifactStore, compute_artifact_digest, utc_now_iso, write_json
from testtube.core.discovery import default_adapters
from testtube.core.environment import capture_environment
from testtube.models import RunPlan, RunResults, TestExecutionResult


def execute_plan(
    plan: RunPlan,
    project_root: Path,
    run_dir: Path,
    build_dir: Path | None = None,
    build_config: str = "",
    extra_capabilities: tuple[str, ...] = (),
    adapters: dict[AdapterKind, TestAdapter] | None = None,
    expected_manifest_hash: str | None = None,
) -> RunResults:
    """Execute a frozen RunPlan and write normalized results and logs to run_dir."""
    resolved_root = project_root.resolve()
    store = RunArtifactStore(run_dir)
    store.prepare()
    write_json(store.plan_path, plan.to_dict())

    runner_errors: list[str] = []
    recomputed_plan_hash = canonical_sha256(plan.payload_without_hash())
    if recomputed_plan_hash != plan.plan_hash:
        runner_errors.append(
            f"Plan hash mismatch: expected {plan.plan_hash}, recomputed {recomputed_plan_hash}"
        )
    if expected_manifest_hash is not None and expected_manifest_hash != plan.manifest_hash:
        runner_errors.append(
            f"Manifest hash mismatch: plan has {plan.manifest_hash}, current manifest has {expected_manifest_hash}"
        )

    pre_env = capture_environment(resolved_root, build_dir=build_dir, extra_capabilities=extra_capabilities)
    if pre_env.is_git_repo and plan.candidate_sha not in ("unknown", "") and pre_env.head_sha != plan.candidate_sha:
        runner_errors.append(
            f"Candidate SHA mismatch: plan targets {plan.candidate_sha}, checkout is at {pre_env.head_sha}"
        )

    adapter_map = adapters or default_adapters()
    available_caps = frozenset(pre_env.capabilities)
    context = AdapterContext(
        project_root=resolved_root,
        build_dir=build_dir.resolve() if build_dir else None,
        build_config=build_config,
        available_capabilities=available_caps,
        logs_dir=store.logs_dir,
        native_dir=store.native_dir,
    )

    started_at = utc_now_iso()
    start_mono = time.monotonic()
    run_id = uuid.uuid4().hex[:12]
    results: list[TestExecutionResult] = []

    if runner_errors:
        for planned in plan.selected:
            results.append(
                TestExecutionResult(
                    test_id=planned.test.id,
                    contracts=planned.test.contracts,
                    adapter=planned.test.adapter.value,
                    required=planned.required,
                    status=TestStatus.NOT_RUN,
                    exit_code=None,
                    duration_seconds=0.0,
                    executed_cases=0,
                    passed_cases=0,
                    failed_cases=0,
                    skipped_cases=0,
                    command=planned.test.command,
                    cwd=str(resolved_root),
                    reason="Run aborted before execution due to plan integrity error",
                )
            )
    else:
        for planned in plan.selected:
            test_def = planned.test
            missing_caps = sorted(
                cap for cap in test_def.required_capabilities if cap not in available_caps
            )
            if missing_caps:
                results.append(
                    TestExecutionResult(
                        test_id=test_def.id,
                        contracts=test_def.contracts,
                        adapter=test_def.adapter.value,
                        required=planned.required,
                        status=TestStatus.SKIPPED,
                        exit_code=None,
                        duration_seconds=0.0,
                        executed_cases=0,
                        passed_cases=0,
                        failed_cases=0,
                        skipped_cases=1,
                        command=test_def.command,
                        cwd=str(resolved_root),
                        reason=f"Missing required capability: {', '.join(missing_caps)}",
                    )
                )
                continue

            elapsed = time.monotonic() - start_mono
            remaining = plan.global_budget_seconds - elapsed
            if remaining <= 0:
                results.append(
                    TestExecutionResult(
                        test_id=test_def.id,
                        contracts=test_def.contracts,
                        adapter=test_def.adapter.value,
                        required=planned.required,
                        status=TestStatus.NOT_RUN,
                        exit_code=None,
                        duration_seconds=0.0,
                        executed_cases=0,
                        passed_cases=0,
                        failed_cases=0,
                        skipped_cases=0,
                        command=test_def.command,
                        cwd=str(resolved_root),
                        reason="Global execution budget exhausted",
                    )
                )
                continue

            adapter = adapter_map.get(test_def.adapter)
            if adapter is None:
                results.append(
                    TestExecutionResult(
                        test_id=test_def.id,
                        contracts=test_def.contracts,
                        adapter=test_def.adapter.value,
                        required=planned.required,
                        status=TestStatus.ERROR,
                        exit_code=None,
                        duration_seconds=0.0,
                        executed_cases=0,
                        passed_cases=0,
                        failed_cases=0,
                        skipped_cases=0,
                        command=test_def.command,
                        cwd=str(resolved_root),
                        reason=f"Unsupported adapter: {test_def.adapter.value}",
                    )
                )
                continue

            effective_timeout = min(test_def.timeout_seconds, remaining)
            results.append(adapter.execute(test_def, planned.required, context, effective_timeout))

    post_env = capture_environment(resolved_root, build_dir=build_dir, extra_capabilities=extra_capabilities)
    snapshot_changed = (
        pre_env.head_sha != post_env.head_sha
        or pre_env.tree_dirty != post_env.tree_dirty
        or pre_env.diff_hash != post_env.diff_hash
    )
    artifact_paths = sorted({path for item in results for path in item.artifact_paths})
    artifact_hash = compute_artifact_digest([Path(path) for path in artifact_paths])
    finished_at = utc_now_iso()

    run_results = RunResults(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        project=plan.project,
        tier=plan.tier,
        baseline_sha=plan.baseline_sha,
        candidate_sha=plan.candidate_sha,
        manifest_hash=plan.manifest_hash,
        policy_hash=plan.policy_hash,
        plan_hash=plan.plan_hash,
        started_at=started_at,
        finished_at=finished_at,
        snapshot_changed=snapshot_changed,
        pre_env=pre_env,
        post_env=post_env,
        results=tuple(results),
        build_dir=str(build_dir.resolve()) if build_dir else "",
        build_config=build_config,
        artifact_hash=artifact_hash,
        runner_errors=tuple(runner_errors),
    )
    write_json(store.results_path, run_results.to_dict())
    return run_results
