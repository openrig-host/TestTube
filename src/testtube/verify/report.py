"""JSON, JUnit XML, and Markdown report writers for TestTube verification receipts."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from testtube.constants import JUNIT_FILENAME, RECEIPT_FILENAME, REPORT_MD_FILENAME, GateState, TestStatus
from testtube.core.artifacts import write_json
from testtube.models import VerificationReceipt


def render_junit_xml(receipt: VerificationReceipt) -> str:
    total = len(receipt.test_outcomes)
    failed = sum(
        1
        for item in receipt.test_outcomes
        if item["status"] in {TestStatus.FAIL.value, TestStatus.CRASH.value, TestStatus.TIMEOUT.value, TestStatus.FLAKY.value}
    )
    errors = sum(
        1 for item in receipt.test_outcomes if item["status"] in {TestStatus.ERROR.value, TestStatus.NOT_RUN.value}
    )
    skipped = sum(
        1
        for item in receipt.test_outcomes
        if item["status"] in {TestStatus.SKIPPED.value, TestStatus.KNOWN_FAIL.value}
    )

    suite = ET.Element(
        "testsuite",
        attrib={
            "name": f"testtube.{receipt.project}.{receipt.tier}",
            "tests": str(total),
            "failures": str(failed),
            "errors": str(errors),
            "skipped": str(skipped),
        },
    )
    for item in receipt.test_outcomes:
        case = ET.SubElement(
            suite,
            "testcase",
            attrib={
                "classname": f"testtube.{receipt.project}",
                "name": str(item["test_id"]),
                "time": f"{float(item['duration_seconds']):.6f}",
            },
        )
        status = item["status"]
        reason = str(item.get("reason", ""))
        if status in {TestStatus.FAIL.value, TestStatus.CRASH.value, TestStatus.TIMEOUT.value, TestStatus.FLAKY.value}:
            fail_el = ET.SubElement(case, "failure", attrib={"type": status, "message": reason or status})
            fail_el.text = reason or status
        elif status in {TestStatus.ERROR.value, TestStatus.NOT_RUN.value}:
            err_el = ET.SubElement(case, "error", attrib={"type": status, "message": reason or status})
            err_el.text = reason or status
        elif status in {TestStatus.SKIPPED.value, TestStatus.KNOWN_FAIL.value}:
            ET.SubElement(case, "skipped", attrib={"message": reason or status})

    if not receipt.test_outcomes and receipt.gate is not GateState.PASS:
        case = ET.SubElement(
            suite,
            "testcase",
            attrib={"classname": f"testtube.{receipt.project}", "name": "gate.integrity", "time": "0.0"},
        )
        err_el = ET.SubElement(case, "error", attrib={"type": receipt.gate.value, "message": "No test outcomes"})
        err_el.text = "; ".join(receipt.integrity_errors) or "Zero test outcomes"

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def render_markdown_report(receipt: VerificationReceipt) -> str:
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


def write_verification_reports(receipt: VerificationReceipt, out_dir: Path) -> dict[str, Path]:
    resolved = out_dir.resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    receipt_path = resolved / RECEIPT_FILENAME
    junit_path = resolved / JUNIT_FILENAME
    report_path = resolved / REPORT_MD_FILENAME
    write_json(receipt_path, receipt.to_dict())
    junit_path.write_text(render_junit_xml(receipt), encoding="utf-8")
    report_path.write_text(render_markdown_report(receipt), encoding="utf-8")
    return {
        "receipt": receipt_path,
        "junit": junit_path,
        "report_md": report_path,
    }
