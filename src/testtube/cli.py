"""Command-line interface for TestTube v0.1."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from testtube import __version__
from testtube.adapt.planner import build_plan, explain_test
from testtube.adapt.proposals import generate_proposals
from testtube.constants import DEFAULT_RUN_DIR_NAME, ExitCode, GateState
from testtube.contracts import (
    ValidationError,
    load_manifest,
    load_plan,
    load_policy,
    validate_build_dir,
    validate_output_dir,
)
from testtube.core.artifacts import utc_now_iso, write_json
from testtube.core.discovery import discover_tests
from testtube.core.environment import capture_environment, find_ctest_executable, find_tool_executable, resolve_git_sha
from testtube.core.runner import execute_plan
from testtube.verify.evaluator import evaluate_run, evaluate_run_directory
from testtube.verify.report import write_verification_reports


def _gate_to_exit_code(gate: GateState) -> ExitCode:
    if gate is GateState.PASS:
        return ExitCode.PASS
    if gate is GateState.FAIL:
        return ExitCode.FAIL
    return ExitCode.INCONCLUSIVE


def _print_json(payload: dict[str, object]) -> None:
    print(json.dumps(payload, indent=2))


def _resolve_optional_build_dir(raw: str | None) -> Path | None:
    if not raw:
        return None
    return validate_build_dir(raw)


def _default_run_dir(project_root: Path, prefix: str) -> Path:
    stamp = utc_now_iso().replace(":", "").replace("-", "")
    return project_root.resolve() / DEFAULT_RUN_DIR_NAME / f"{prefix}-{stamp}"


def _cmd_doctor(args: argparse.Namespace) -> int:
    project_root = Path(args.project).resolve()
    manifest = load_manifest(Path(args.manifest))
    build_dir = _resolve_optional_build_dir(args.build_dir)
    extra_caps = tuple(args.capability or ())
    env = capture_environment(project_root, build_dir=build_dir, extra_capabilities=extra_caps)
    discovery = discover_tests(
        manifest,
        project_root,
        available_capabilities=frozenset(env.capabilities),
        build_dir=build_dir,
        build_config=args.config or "",
    )
    payload: dict[str, object] = {
        "ok": discovery.ok,
        "testtube_version": __version__,
        "project": manifest.project,
        "manifest_hash": manifest.manifest_hash,
        "environment": env.to_dict(),
        "tools": {
            "cmake": find_tool_executable("cmake") or "",
            "ctest": find_ctest_executable() or "",
        },
        "discovery_errors": list(discovery.errors),
        "discovered_count": len(discovery.items),
    }
    _print_json(payload)
    return int(ExitCode.PASS if discovery.ok else ExitCode.INCONCLUSIVE)


def _cmd_discover(args: argparse.Namespace) -> int:
    project_root = Path(args.project).resolve()
    manifest = load_manifest(Path(args.manifest))
    build_dir = _resolve_optional_build_dir(args.build_dir)
    extra_caps = tuple(args.capability or ())
    env = capture_environment(project_root, build_dir=build_dir, extra_capabilities=extra_caps)
    report = discover_tests(
        manifest,
        project_root,
        available_capabilities=frozenset(env.capabilities),
        build_dir=build_dir,
        build_config=args.config or "",
        tier_filter=args.tier,
    )
    _print_json(report.to_dict())
    return int(ExitCode.PASS if report.ok else ExitCode.INCONCLUSIVE)


def _cmd_plan(args: argparse.Namespace) -> int:
    project_root = Path(args.project).resolve()
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    policy_path = Path(args.policy).resolve() if args.policy else None
    policy = load_policy(policy_path) if policy_path else None
    env = capture_environment(project_root)
    base_sha = resolve_git_sha(project_root, args.base) if args.base else env.head_sha
    head_sha = resolve_git_sha(project_root, args.head) if args.head else env.head_sha
    plan = build_plan(
        manifest,
        tier=args.tier or (policy.tier if policy else "pr"),
        baseline_sha=base_sha,
        candidate_sha=head_sha,
        policy=policy,
        project_root=project_root,
        base=args.base,
        head=args.head,
        manifest_path=manifest_path,
        policy_path=policy_path,
    )
    out_path = Path(args.out).resolve()
    plan_payload = plan.to_dict()
    output_payload: dict[str, object] = {
        "plan": str(out_path),
        "plan_hash": plan.plan_hash,
        "tier": plan.tier,
        "selected": len(plan.selected),
        "excluded": len(plan.excluded),
        "fallback_reason": plan.fallback_reason,
        "coverage_gaps": list(plan.impact_summary.get("coverage_gaps", [])),
    }
    if args.propose:
        report = generate_proposals(
            manifest=manifest,
            impact_summary=plan.impact_summary,
            plan=plan,
            project_root=project_root,
        )
        proposal_payload = report.to_dict()
        plan_payload["proposals"] = proposal_payload
        output_payload["proposals"] = proposal_payload
        proposals_out = getattr(args, "proposals_out", None)
        if proposals_out:
            write_json(Path(proposals_out).resolve(), proposal_payload)
    write_json(out_path, plan_payload)
    _print_json(output_payload)
    return int(ExitCode.PASS)


def _cmd_run(args: argparse.Namespace) -> int:
    project_root = Path(args.project).resolve() if args.project else Path.cwd().resolve()
    plan = load_plan(Path(args.plan))
    build_dir = _resolve_optional_build_dir(args.build_dir)
    run_dir = validate_output_dir(args.out)
    extra_caps = tuple(args.capability or ())
    results = execute_plan(
        plan,
        project_root=project_root,
        run_dir=run_dir,
        build_dir=build_dir,
        build_config=args.config or "",
        extra_capabilities=extra_caps,
    )
    _print_json(
        {
            "run_dir": str(run_dir),
            "run_id": results.run_id,
            "plan_hash": results.plan_hash,
            "results_count": len(results.results),
            "runner_errors": list(results.runner_errors),
        }
    )
    return int(ExitCode.INCONCLUSIVE if results.runner_errors else ExitCode.PASS)


def _cmd_verify(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    policy = load_policy(Path(args.policy))
    out_dir = validate_output_dir(args.out) if args.out else run_dir
    receipt = evaluate_run_directory(run_dir, policy)
    paths = write_verification_reports(receipt, out_dir)
    _print_json(
        {
            "gate": receipt.gate.value,
            "release_eligible": receipt.release_eligible,
            "receipt": str(paths["receipt"]),
            "junit": str(paths["junit"]),
            "report_md": str(paths["report_md"]),
            "counts": receipt.counts,
        }
    )
    return int(_gate_to_exit_code(receipt.gate))


def _cmd_check(args: argparse.Namespace) -> int:
    project_root = Path(args.project).resolve()
    manifest_path = Path(args.manifest).resolve()
    manifest = load_manifest(manifest_path)
    policy_path = Path(args.policy).resolve()
    policy = load_policy(policy_path)
    build_dir = _resolve_optional_build_dir(args.build_dir)
    extra_caps = tuple(args.capability or ())
    env = capture_environment(project_root, build_dir=build_dir, extra_capabilities=extra_caps)
    base_sha = resolve_git_sha(project_root, args.base) if args.base else env.head_sha
    head_sha = resolve_git_sha(project_root, args.head) if args.head else env.head_sha
    tier = args.tier or policy.tier
    plan = build_plan(
        manifest,
        tier=tier,
        baseline_sha=base_sha,
        candidate_sha=head_sha,
        policy=policy,
        project_root=project_root,
        base=args.base,
        head=args.head,
        manifest_path=manifest_path,
        policy_path=policy_path,
    )
    out_dir = validate_output_dir(args.out) if args.out else _default_run_dir(project_root, f"check-{tier}")
    results = execute_plan(
        plan,
        project_root=project_root,
        run_dir=out_dir,
        build_dir=build_dir,
        build_config=args.config or "",
        extra_capabilities=extra_caps,
        expected_manifest_hash=manifest.manifest_hash,
    )
    receipt = evaluate_run(plan, results.to_dict(), policy)
    report = generate_proposals(
        manifest=manifest,
        impact_summary=plan.impact_summary,
        plan=plan,
        project_root=project_root,
    )
    paths = write_verification_reports(receipt, out_dir, proposals=report)
    _print_json(
        {
            "gate": receipt.gate.value,
            "release_eligible": receipt.release_eligible,
            "run_dir": str(out_dir),
            "receipt": str(paths["receipt"]),
            "junit": str(paths["junit"]),
            "report_md": str(paths["report_md"]),
            "counts": receipt.counts,
            "failures": len(receipt.failures),
            "integrity_errors": list(receipt.integrity_errors),
            "fallback_reason": plan.fallback_reason,
            "coverage_gaps": list(plan.impact_summary.get("coverage_gaps", [])),
        }
    )
    return int(_gate_to_exit_code(receipt.gate))


def _cmd_baseline(args: argparse.Namespace) -> int:
    project_root = Path(args.project).resolve()
    manifest = load_manifest(Path(args.manifest))
    policy = load_policy(Path(args.policy)) if args.policy else None
    build_dir = _resolve_optional_build_dir(args.build_dir)
    extra_caps = tuple(args.capability or ())
    env = capture_environment(project_root, build_dir=build_dir, extra_capabilities=extra_caps)
    candidate_sha = resolve_git_sha(project_root, args.candidate) if args.candidate else env.head_sha
    plan = build_plan(
        manifest,
        tier="all",
        baseline_sha=candidate_sha,
        candidate_sha=candidate_sha,
        policy=policy,
        fallback_reason="baseline run captures full enabled suite",
    )
    out_dir = validate_output_dir(args.out) if args.out else _default_run_dir(project_root, "baseline")
    results = execute_plan(
        plan,
        project_root=project_root,
        run_dir=out_dir,
        build_dir=build_dir,
        build_config=args.config or "",
        extra_capabilities=extra_caps,
        expected_manifest_hash=manifest.manifest_hash,
    )
    payload: dict[str, object] = {
        "run_dir": str(out_dir),
        "run_id": results.run_id,
        "candidate_sha": candidate_sha,
        "results_count": len(results.results),
        "runner_errors": list(results.runner_errors),
    }
    if policy is not None:
        receipt = evaluate_run(plan, results.to_dict(), policy)
        paths = write_verification_reports(receipt, out_dir)
        payload["gate"] = receipt.gate.value
        payload["receipt"] = str(paths["receipt"])
        payload["report_md"] = str(paths["report_md"])
        payload["counts"] = receipt.counts
        _print_json(payload)
        return int(_gate_to_exit_code(receipt.gate))
    _print_json(payload)
    return int(ExitCode.INCONCLUSIVE if results.runner_errors else ExitCode.PASS)


def _cmd_explain(args: argparse.Namespace) -> int:
    plan = load_plan(Path(args.plan))
    explanation = explain_test(plan, args.test)
    if explanation is None:
        print(f"Test ID not present in plan: {args.test}", file=sys.stderr)
        return int(ExitCode.CONFIG_ERROR)
    if args.propose:
        manifest_path = Path(args.manifest).resolve() if args.manifest else None
        manifest = load_manifest(manifest_path) if manifest_path else None
        project_root = manifest_path.parent if manifest_path else None
        report = generate_proposals(
            manifest=manifest,
            impact_summary=plan.impact_summary,
            plan=plan,
            project_root=project_root,
        )
        proposal_payload = report.to_dict()
        explanation["proposals"] = proposal_payload
        proposals_out = getattr(args, "proposals_out", None)
        if proposals_out:
            write_json(Path(proposals_out).resolve(), proposal_payload)
    _print_json(explanation)
    return int(ExitCode.PASS)


def _cmd_propose(args: argparse.Namespace) -> int:
    manifest_path = Path(args.manifest).resolve() if args.manifest else None
    manifest = load_manifest(manifest_path) if manifest_path else None
    policy_path = Path(args.policy).resolve() if args.policy else None
    policy = load_policy(policy_path) if policy_path else None
    if manifest is None and not args.plan:
        raise ValidationError("propose requires --manifest or --plan")
    if args.project:
        project_root = Path(args.project).resolve()
    elif manifest_path is not None:
        project_root = manifest_path.parent
    else:
        project_root = Path.cwd().resolve()

    plan_obj = None
    if args.plan:
        plan_obj = load_plan(Path(args.plan))
        if manifest is not None and plan_obj.manifest_hash and plan_obj.manifest_hash != manifest.manifest_hash:
            raise ValidationError(
                "propose: --plan manifest_hash does not match --manifest"
            )
    elif manifest is not None and (args.base is not None or args.head is not None):
        plan_obj = build_plan(
            manifest,
            tier=args.tier or (policy.tier if policy else "pr"),
            policy=policy,
            project_root=project_root,
            base=args.base,
            head=args.head,
            manifest_path=manifest_path,
            policy_path=policy_path,
        )
    impact_summary = plan_obj.impact_summary if plan_obj is not None else None
    report = generate_proposals(
        manifest=manifest,
        impact_summary=impact_summary,
        plan=plan_obj,
        project_root=project_root,
    )
    payload = report.to_dict()
    if args.out:
        write_json(Path(args.out).resolve(), payload)
    _print_json(payload)
    return int(ExitCode.PASS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="testtube",
        description="Change-aware software testing and independent verification CLI.",
    )
    parser.add_argument("--version", action="version", version=f"testtube {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doctor = sub.add_parser("doctor", help="Check toolchain, manifest, capabilities, and discovery.")
    p_doctor.add_argument("--project", required=True)
    p_doctor.add_argument("--manifest", required=True)
    p_doctor.add_argument("--build-dir")
    p_doctor.add_argument("--config")
    p_doctor.add_argument("--capability", action="append")
    p_doctor.set_defaults(handler=_cmd_doctor)

    p_disc = sub.add_parser("discover", help="Discover native and command tests declared in manifest.")
    p_disc.add_argument("--project", required=True)
    p_disc.add_argument("--manifest", required=True)
    p_disc.add_argument("--build-dir")
    p_disc.add_argument("--config")
    p_disc.add_argument("--tier")
    p_disc.add_argument("--capability", action="append")
    p_disc.set_defaults(handler=_cmd_discover)

    p_base = sub.add_parser("baseline", help="Execute full enabled suite and record baseline evidence.")
    p_base.add_argument("--project", required=True)
    p_base.add_argument("--manifest", required=True)
    p_base.add_argument("--policy")
    p_base.add_argument("--candidate")
    p_base.add_argument("--build-dir")
    p_base.add_argument("--config")
    p_base.add_argument("--capability", action="append")
    p_base.add_argument("--out")
    p_base.set_defaults(handler=_cmd_baseline)

    p_plan = sub.add_parser("plan", help="Produce a deterministic hashed RunPlan.")
    p_plan.add_argument("--project", required=True)
    p_plan.add_argument("--manifest", required=True)
    p_plan.add_argument("--policy")
    p_plan.add_argument("--base")
    p_plan.add_argument("--head")
    p_plan.add_argument("--tier")
    p_plan.add_argument("--out", required=True)
    p_plan.add_argument("--propose", action="store_true", help="Attach advisory-only coverage proposals.")
    p_plan.add_argument("--proposals-out")
    p_plan.set_defaults(handler=_cmd_plan)

    p_run = sub.add_parser("run", help="Execute a frozen RunPlan and persist raw evidence.")
    p_run.add_argument("--plan", required=True)
    p_run.add_argument("--project")
    p_run.add_argument("--build-dir")
    p_run.add_argument("--config")
    p_run.add_argument("--capability", action="append")
    p_run.add_argument("--out", required=True)
    p_run.set_defaults(handler=_cmd_run)

    p_verify = sub.add_parser("verify", help="Re-evaluate an existing run directory against a policy.")
    p_verify.add_argument("--run", required=True)
    p_verify.add_argument("--policy", required=True)
    p_verify.add_argument("--out")
    p_verify.set_defaults(handler=_cmd_verify)

    p_check = sub.add_parser("check", help="Compose plan, run, and verify in one step.")
    p_check.add_argument("--project", required=True)
    p_check.add_argument("--manifest", required=True)
    p_check.add_argument("--policy", required=True)
    p_check.add_argument("--base")
    p_check.add_argument("--head")
    p_check.add_argument("--tier")
    p_check.add_argument("--build-dir")
    p_check.add_argument("--config")
    p_check.add_argument("--capability", action="append")
    p_check.add_argument("--out")
    p_check.set_defaults(handler=_cmd_check)

    p_explain = sub.add_parser("explain", help="Explain why a test ID was selected or excluded.")
    p_explain.add_argument("--plan", required=True)
    p_explain.add_argument("--test", required=True)
    p_explain.add_argument("--manifest")
    p_explain.add_argument("--propose", action="store_true", help="Include advisory-only coverage proposals.")
    p_explain.add_argument("--proposals-out")
    p_explain.set_defaults(handler=_cmd_explain)

    p_propose = sub.add_parser(
        "propose",
        help="Emit deterministic advisory-only coverage proposals (never mutates manifests or policies).",
    )
    p_propose.add_argument("--project")
    p_propose.add_argument("--manifest")
    p_propose.add_argument("--policy")
    p_propose.add_argument("--base")
    p_propose.add_argument("--head")
    p_propose.add_argument("--tier")
    p_propose.add_argument("--plan")
    p_propose.add_argument("--out")
    p_propose.set_defaults(handler=_cmd_propose)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except ValidationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIG_ERROR)
    except OSError as exc:
        print(f"Infrastructure error: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIG_ERROR)
