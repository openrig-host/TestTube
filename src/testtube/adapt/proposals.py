"""Deterministic, advisory-only coverage proposals for TestTube.

Proposals inspect coverage gaps, unmapped changed files, and manifest
contracts/tests. They are strictly non-authoritative: this module never edits
manifests or policies, never enables tests, and never changes planner output,
plan hashes, or verification gate verdicts.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from testtube.adapt.git_diff import normalize_posix_path
from testtube.adapt.impact import path_matches_declared
from testtube.constants import SCHEMA_VERSION
from testtube.models import Manifest, RunPlan, TestDefinition

ADVISORY_ONLY = True
KIND_COVERAGE_GAP = "coverage_gap"
KIND_UNMAPPED_CHANGE = "unmapped_change"


def _slug(value: str) -> str:
    text = normalize_posix_path(str(value)).upper()
    chars: list[str] = []
    for char in text:
        if char.isalnum() or char in "._-":
            chars.append(char)
        else:
            chars.append("-")
    slug = "".join(chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "ITEM"


def _unique_test_id(base: str, used: set[str]) -> str:
    candidate = base[:128]
    if candidate not in used:
        used.add(candidate)
        return candidate
    index = 2
    while True:
        suffix = f"-{index}"
        candidate = base[: 128 - len(suffix)] + suffix
        if candidate not in used:
            used.add(candidate)
            return candidate
        index += 1


def _safe_owner_path(owner: str) -> str:
    raw = (owner or "").strip()
    if not raw or "://" in raw or "@" in raw:
        return ""
    normalized = normalize_posix_path(raw)
    if not normalized or normalized.startswith("/"):
        return ""
    if len(normalized) >= 2 and normalized[1] == ":":
        return ""
    try:
        parts = PurePosixPath(normalized).parts
    except ValueError:
        return ""
    if any(part == ".." for part in parts):
        return ""
    last = normalized.rsplit("/", 1)[-1]
    if "/" not in normalized and "." not in last:
        return ""
    return normalized


def _tests_by_contract(manifest: Manifest | None) -> dict[str, list[TestDefinition]]:
    mapping: dict[str, list[TestDefinition]] = {}
    if manifest is None:
        return mapping
    for test_def in manifest.tests:
        for contract_id in test_def.contracts:
            mapping.setdefault(contract_id, []).append(test_def)
    return mapping


def _compute_manifest_coverage_gaps(manifest: Manifest | None) -> set[str]:
    if manifest is None:
        return set()
    covered: set[str] = set()
    for test_def in manifest.tests:
        if test_def.enabled:
            covered.update(test_def.contracts)
    return {contract.id for contract in manifest.contracts if contract.id not in covered}


def _normalize_impact_summary(
    impact_summary: Any,
    plan: RunPlan | None,
) -> tuple[dict[str, Any], RunPlan | None]:
    if plan is None and impact_summary is not None and hasattr(impact_summary, "payload_without_hash"):
        plan = impact_summary  # type: ignore[assignment]
    if isinstance(impact_summary, RunPlan) or (impact_summary is not None and hasattr(impact_summary, "payload_without_hash")):
        plan = impact_summary  # type: ignore[assignment]
        impact_summary = plan.impact_summary
    elif impact_summary is not None and not isinstance(impact_summary, dict) and hasattr(impact_summary, "summary"):
        try:
            impact_summary = impact_summary.summary()
        except Exception:
            impact_summary = None
    if impact_summary is None and plan is not None:
        impact_summary = plan.impact_summary
    if not isinstance(impact_summary, dict):
        return {}, plan
    return impact_summary, plan


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    kind: str
    suggested_test_id: str
    target_paths: tuple[str, ...]
    contracts: tuple[str, ...]
    rationale: str
    confidence: float
    advisory_only: bool = ADVISORY_ONLY

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.proposal_id,
            "proposal_id": self.proposal_id,
            "kind": self.kind,
            "suggested_test_id": self.suggested_test_id,
            "target_paths": list(self.target_paths),
            "contracts": list(self.contracts),
            "rationale": self.rationale,
            "confidence": self.confidence,
            "advisory_only": True,
        }


@dataclass(frozen=True)
class ProposalReport:
    schema_version: int
    project: str
    advisory_only: bool
    manifest_hash: str
    plan_hash: str
    coverage_gaps: tuple[str, ...]
    unmapped_files: tuple[str, ...]
    proposals: tuple[Proposal, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project": self.project,
            "advisory_only": True,
            "manifest_hash": self.manifest_hash,
            "plan_hash": self.plan_hash,
            "coverage_gaps": list(self.coverage_gaps),
            "unmapped_files": list(self.unmapped_files),
            "proposal_count": len(self.proposals),
            "proposals": [proposal.to_dict() for proposal in self.proposals],
        }


def generate_proposals(
    manifest: Manifest | None = None,
    impact_summary: dict[str, Any] | Any | None = None,
    plan: RunPlan | None = None,
    project: str = "",
    project_root: str | Path | None = None,
    manifest_hash: str = "",
    plan_hash: str = "",
) -> ProposalReport:
    """Generate deterministic advisory coverage proposals without mutating inputs."""
    summary, resolved_plan = _normalize_impact_summary(impact_summary, plan)
    if project_root is not None:
        # Accepted for API symmetry; proposals never read or write project files.
        _ = Path(project_root)

    project_name = project or (resolved_plan.project if resolved_plan else "") or (manifest.project if manifest else "unknown")
    resolved_manifest_hash = manifest_hash or (resolved_plan.manifest_hash if resolved_plan else "") or (manifest.manifest_hash if manifest else "")
    resolved_plan_hash = plan_hash or (resolved_plan.plan_hash if resolved_plan else "")

    gaps: set[str] = set()
    if isinstance(summary, dict):
        for item in summary.get("coverage_gaps", []) or []:
            if isinstance(item, str) and item.strip():
                gaps.add(item.strip())
    gaps.update(_compute_manifest_coverage_gaps(manifest))
    coverage_gap_ids = tuple(sorted(gaps))

    unmapped_set: set[str] = set()
    if isinstance(summary, dict):
        for item in summary.get("unmapped_files", []) or []:
            if isinstance(item, str) and item.strip():
                unmapped_set.add(normalize_posix_path(item))
    unmapped_files = tuple(sorted(path for path in unmapped_set if path))

    contract_map = manifest.contract_map() if manifest is not None else {}
    tests_by_contract = _tests_by_contract(manifest)
    used_ids: set[str] = set()
    proposals: list[Proposal] = []

    for contract_id in coverage_gap_ids:
        contract = contract_map.get(contract_id)
        target_paths: set[str] = set()
        if contract is not None:
            owner_path = _safe_owner_path(contract.owner)
            if owner_path:
                target_paths.add(owner_path)
        for test_def in tests_by_contract.get(contract_id, []):
            for declared in test_def.paths:
                normalized = normalize_posix_path(declared)
                if normalized:
                    target_paths.add(normalized)
        ordered_targets = tuple(sorted(target_paths))
        suggested_id = _unique_test_id(
            f"PROP-COVERAGE-{_slug(contract_id)}",
            used_ids,
        )
        if contract is not None:
            intent = " ".join(contract.intent.split())[:160]
            intent_suffix = f" ({intent})" if intent else ""
            rationale = (
                f"Contract '{contract_id}'{intent_suffix} has zero enabled tests mapped to it; "
                "add an enabled test covering its declared path(s). Advisory only."
            )
        else:
            rationale = (
                f"Coverage gap reported for contract '{contract_id}' with zero enabled tests; "
                "add an enabled test covering the contract. Advisory only."
            )
        confidence = 0.85 if ordered_targets else 0.7
        proposals.append(
            Proposal(
                proposal_id=f"PROP-{_slug(contract_id)}",
                kind=KIND_COVERAGE_GAP,
                suggested_test_id=suggested_id,
                target_paths=ordered_targets,
                contracts=(contract_id,),
                rationale=rationale,
                confidence=confidence,
                advisory_only=True,
            )
        )

    for path in unmapped_files:
        related_contracts: list[str] = []
        if manifest is not None:
            for contract in manifest.contracts:
                owner_path = _safe_owner_path(contract.owner)
                if owner_path and (
                    path_matches_declared(path, owner_path)
                    or path_matches_declared(owner_path, path)
                ):
                    related_contracts.append(contract.id)
        related = tuple(sorted(set(related_contracts)))
        suggested_id = _unique_test_id(
            f"PROP-UNMAPPED-{_slug(path)}",
            used_ids,
        )
        target_text = ", ".join(related) if related else "none"
        proposals.append(
            Proposal(
                proposal_id=f"PROP-UNMAPPED-{_slug(path)}",
                kind=KIND_UNMAPPED_CHANGE,
                suggested_test_id=suggested_id,
                target_paths=(path,),
                contracts=related,
                rationale=(
                    f"Changed file '{path}' matches no declared test path; add or extend a test "
                    f"declaring this path to avoid a conservative full-suite fallback. "
                    f"Related contracts: {target_text}. Advisory only."
                ),
                confidence=0.7 if related else 0.6,
                advisory_only=True,
            )
        )

    ordered_proposals = tuple(
        sorted(proposals, key=lambda item: (item.kind, item.proposal_id, item.suggested_test_id))
    )
    return ProposalReport(
        schema_version=SCHEMA_VERSION,
        project=project_name,
        advisory_only=True,
        manifest_hash=resolved_manifest_hash,
        plan_hash=resolved_plan_hash,
        coverage_gaps=coverage_gap_ids,
        unmapped_files=unmapped_files,
        proposals=ordered_proposals,
    )


def proposals_from_plan(
    plan: RunPlan,
    manifest: Manifest | None = None,
    project_root: str | Path | None = None,
) -> ProposalReport:
    """Convenience wrapper generating proposals from a frozen RunPlan."""
    return generate_proposals(
        manifest=manifest,
        impact_summary=plan.impact_summary,
        plan=plan,
        project_root=project_root,
    )


build_proposals = generate_proposals
propose = generate_proposals
