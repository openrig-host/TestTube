"""JSON, JUnit XML, and Markdown report writers for TestTube verification receipts."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from testtube.adapt.proposals import ProposalReport, generate_proposals
from testtube.constants import JUNIT_FILENAME, RECEIPT_FILENAME, REPORT_MD_FILENAME, GateState, TestStatus
from testtube.core.artifacts import write_json
from testtube.models import VerificationReceipt

_MD_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _as_str_list(value: Any) -> list[str]:
    """Coerce a possibly-malformed list to a list of strings (never raises)."""
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, str)]


def _md_safe(value: Any, limit: int = 300) -> str:
    """Sanitize untrusted text for inline Markdown: drop control chars/newlines,
    neutralize backticks and backslashes, collapse whitespace, bound length."""
    text = str(value)
    text = _MD_CONTROL_RE.sub(" ", text)
    text = text.replace("`", "'").replace("\\", "/")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _proposal_payload(receipt: VerificationReceipt, proposals: ProposalReport | dict[str, Any] | None) -> dict[str, Any] | None:
    if isinstance(proposals, ProposalReport):
        return proposals.to_dict()
    if isinstance(proposals, dict):
        return proposals
    if proposals is None and receipt.impact_summary:
        return generate_proposals(
            impact_summary=receipt.impact_summary,
            project=receipt.project,
        ).to_dict()
    return None


def render_junit_xml(receipt: VerificationReceipt) -> str:
    fail_statuses = {
        TestStatus.FAIL.value,
        TestStatus.CRASH.value,
        TestStatus.TIMEOUT.value,
        TestStatus.FLAKY.value,
    }
    error_statuses = {TestStatus.ERROR.value, TestStatus.NOT_RUN.value}
    skip_statuses = {TestStatus.SKIPPED.value, TestStatus.KNOWN_FAIL.value}

    cases: list[ET.Element] = []
    failed = 0
    errors = 0
    skipped = 0
    for item in receipt.test_outcomes:
        case = ET.Element(
            "testcase",
            attrib={
                "classname": f"testtube.{receipt.project}",
                "name": str(item["test_id"]),
                "time": f"{float(item['duration_seconds']):.6f}",
            },
        )
        status = item["status"]
        reason = str(item.get("reason", ""))
        if status in fail_statuses:
            failed += 1
            fail_el = ET.SubElement(case, "failure", attrib={"type": status, "message": reason or status})
            fail_el.text = reason or status
        elif status in error_statuses:
            errors += 1
            err_el = ET.SubElement(case, "error", attrib={"type": status, "message": reason or status})
            err_el.text = reason or status
        elif status in skip_statuses:
            skipped += 1
            ET.SubElement(case, "skipped", attrib={"message": reason or status})
        cases.append(case)

    # A non-PASS gate must never render as an all-green JUnit report: when no
    # test case carries a failure/error, add an explicit gate-level error case.
    if receipt.gate is not GateState.PASS and (failed + errors) == 0:
        errors += 1
        details = "; ".join(receipt.integrity_errors)
        if receipt.known_failures:
            known = "; ".join(
                f"{kf.get('test_id')}: {kf.get('issue')}" for kf in receipt.known_failures
            )
            details = f"{details}; known failures: {known}" if details else f"known failures: {known}"
        if not details:
            details = f"Gate {receipt.gate.value} with no failing test cases"
            if not receipt.test_outcomes:
                details += " and zero test outcomes"
        gate_case = ET.Element(
            "testcase",
            attrib={
                "classname": f"testtube.{receipt.project}",
                "name": "gate.integrity",
                "time": "0.0",
            },
        )
        err_el = ET.SubElement(
            gate_case, "error", attrib={"type": receipt.gate.value, "message": details[:1024]}
        )
        err_el.text = details[:4096]
        cases.append(gate_case)

    suite = ET.Element(
        "testsuite",
        attrib={
            "name": f"testtube.{receipt.project}.{receipt.tier}",
            "tests": str(len(cases)),
            "failures": str(failed),
            "errors": str(errors),
            "skipped": str(skipped),
        },
    )
    for case in cases:
        suite.append(case)

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def render_markdown_report(
    receipt: VerificationReceipt,
    proposals: ProposalReport | dict[str, Any] | None = None,
) -> str:
    lines: list[str] = [
        f"# TestTube Verification Report: {receipt.project}",
        "",
        f"- **Gate:** `{receipt.gate.value}`",
        f"- **Release eligible:** `{receipt.release_eligible}`",
        f"- **Run ID:** `{receipt.run_id}`",
        f"- **Tier:** `{receipt.tier}`",
        f"- **Baseline SHA:** `{receipt.baseline_sha}`",
        f"- **Candidate SHA:** `{receipt.candidate_sha}`",
        f"- **Tree dirty:** `{receipt.tree_dirty}` | **Snapshot changed:** `{receipt.snapshot_changed}`",
        f"- **Manifest hash:** `{receipt.manifest_hash[:16]}`",
        f"- **Policy hash:** `{receipt.policy_hash[:16]}`",
        f"- **Plan hash:** `{receipt.plan_hash[:16]}`",
    ]
    if receipt.artifact_hash:
        lines.append(f"- **Artifact hash:** `{receipt.artifact_hash[:16]}`")

    if receipt.impact_summary:
        impact = receipt.impact_summary
        lines.extend(["", "## Impact Summary", ""])
        base_ref = impact.get("base_ref", "")
        head_ref = impact.get("head_ref", "")
        base_sha = impact.get("base_sha", "")
        head_sha = impact.get("head_sha", "")
        if base_ref or base_sha:
            lines.append(f"- **Base:** `{base_ref}` -> `{base_sha}`")
        if head_ref or head_sha:
            lines.append(f"- **Head:** `{head_ref}` -> `{head_sha}`")
        if impact.get("comparison_method"):
            lines.append(f"- **Comparison method:** `{impact.get('comparison_method')}`")
        fallback = impact.get("fallback_reason", "")
        lines.append(f"- **Fallback reason:** `{fallback}`" if fallback else "- **Fallback reason:** none")
        changed_files = _as_str_list(impact.get("changed_files"))
        lines.append(f"- **Changed files:** {len(changed_files)}")
        for path in changed_files:
            lines.append(f"  - `{_md_safe(path)}`")
        coverage_gaps = _as_str_list(impact.get("coverage_gaps"))
        if coverage_gaps:
            lines.append(f"- **Coverage gaps (affected contracts with zero enabled tests):** {', '.join(f'`{_md_safe(gap)}`' for gap in coverage_gaps)}")
        else:
            lines.append("- **Coverage gaps:** none")

    proposal_payload = _proposal_payload(receipt, proposals)
    if proposal_payload is not None:
        raw_items = proposal_payload.get("proposals")
        proposal_items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
        if proposal_items:
            lines.extend(
                [
                    "",
                    "## Advisory Proposals (Non-Authoritative)",
                    "",
                    "- **Advisory only:** `true` (proposals never alter plans, manifests, policies, or gate verdicts)",
                ]
            )
            for item in proposal_items:
                advisory_value = "true" if item.get("advisory_only", True) is True else "false"
                lines.append(
                    f"- **{_md_safe(item.get('proposal_id', ''))}** "
                    f"(`{_md_safe(item.get('kind', ''))}`, "
                    f"suggested test: `{_md_safe(item.get('suggested_test_id', ''))}`, "
                    f"confidence: `{_md_safe(item.get('confidence', ''))}`, "
                    f"advisory_only: `{advisory_value}`)"
                )
                targets = _as_str_list(item.get("target_paths"))
                if targets:
                    lines.append(f"  - Target paths: {', '.join(f'`{_md_safe(path)}`' for path in targets)}")
                lines.append(f"  - Rationale: {_md_safe(item.get('rationale', ''), 400)}")

    lines.extend(
        [
            "",
            "## Summary Counts",
            "",
            "| Status | Count |",
            "| --- | --- |",
        ]
    )
    for key, value in receipt.counts.items():
        if value > 0 or key in {"pass", "fail", "skipped", "not_run"}:
            lines.append(f"| `{key}` | {value} |")

    if receipt.integrity_errors:
        lines.extend(["", "## Integrity Errors", ""])
        for err in receipt.integrity_errors:
            lines.append(f"- {err}")

    if receipt.failures:
        lines.extend(["", "## Failure Dossier", ""])
        for fail in receipt.failures:
            contracts = ", ".join(fail.get("contracts", []))
            lines.append(
                f"- **{fail['test_id']}** (`{fail['status']}`, contracts: `{contracts}`): {fail.get('reason', '')}"
            )
            if fail.get("evidence"):
                lines.append(f"  - Evidence: `{fail['evidence']}`")

    if receipt.known_failures:
        lines.extend(["", "## Known Baseline Failures (Not a Pass)", ""])
        for kf in receipt.known_failures:
            lines.append(
                f"- **{kf['test_id']}** (raw `{kf['raw_status']}`, issue `{kf['issue']}`): {kf.get('reason', '')}"
            )

    if receipt.test_outcomes:
        lines.extend(
            [
                "",
                "## Test Outcomes",
                "",
                "| Test ID | Status | Required | Cases (P/F/S) | Duration (s) | Notes |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in receipt.test_outcomes:
            cases = f"{item['passed_cases']}/{item['failed_cases']}/{item['skipped_cases']}"
            notes = str(item.get("reason", "")).replace("|", "\\|").replace("\n", " ")[:140]
            lines.append(
                f"| `{item['test_id']}` | `{item['status']}` | `{item['required']}` | `{cases}` | "
                f"{float(item['duration_seconds']):.3f} | {notes} |"
            )

    if receipt.unverified_scope:
        lines.extend(["", "## Unverified Scope", ""])
        for entry in receipt.unverified_scope:
            lines.append(f"- {entry}")

    lines.append("")
    return "\n".join(lines)


def write_verification_reports(
    receipt: VerificationReceipt,
    out_dir: Path,
    proposals: ProposalReport | dict[str, Any] | None = None,
) -> dict[str, Path]:
    resolved = out_dir.resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    receipt_path = resolved / RECEIPT_FILENAME
    junit_path = resolved / JUNIT_FILENAME
    report_path = resolved / REPORT_MD_FILENAME
    write_json(receipt_path, receipt.to_dict())
    junit_path.write_text(render_junit_xml(receipt), encoding="utf-8")
    report_path.write_text(render_markdown_report(receipt, proposals=proposals), encoding="utf-8")
    return {
        "receipt": receipt_path,
        "junit": junit_path,
        "report_md": report_path,
    }
