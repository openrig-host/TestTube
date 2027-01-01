"""Run directory creation, log capping, redaction, and artifact persistence."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from testtube.constants import (
    JUNIT_FILENAME,
    LOGS_DIR_NAME,
    MAX_LOG_BYTES,
    PLAN_FILENAME,
    RECEIPT_FILENAME,
    REPORT_MD_FILENAME,
    RESULTS_FILENAME,
    cap_bytes,
    redact_text,
)
from testtube.contracts import ValidationError


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def safe_artifact_stem(test_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in test_id)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def write_capped_log(
    path: Path,
    data: bytes,
    max_bytes: int = MAX_LOG_BYTES,
    truncated: bool = False,
) -> tuple[bool, str]:
    """Write a redacted, size-capped log file and return (truncated, redacted_preview).

    ``truncated`` reports that the source stream exceeded the capture cap
    upstream; the data passed in is already capped to ``max_bytes``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    text = redact_text(data.decode("utf-8", errors="replace"))
    raw_redacted = text.encode("utf-8", errors="replace")
    capped, capped_here = cap_bytes(raw_redacted, max_bytes)
    truncated = truncated or capped_here
    if truncated:
        marker = f"\n[TESTTUBE: log truncated at {max_bytes} bytes]\n".encode("utf-8")
        path.write_bytes(capped + marker)
    else:
        path.write_bytes(capped)
    preview = capped[:4096].decode("utf-8", errors="replace").strip()
    return truncated, preview


def file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def compute_artifact_digest(paths: list[Path]) -> str:
    """Hash the exact executable files a run invoked, or return empty string.

    Paths come from the adapters' own discovery/execution records, so the
    receipt identifies the binaries that actually ran rather than hardcoded
    filenames in the build tree.
    """
    existing = sorted({path.resolve() for path in paths if path.is_file()})
    if not existing:
        return ""
    hasher = hashlib.sha256()
    for path in existing:
        hasher.update(str(path).encode("utf-8"))
        hasher.update(b":")
        hasher.update(file_sha256(path).encode("ascii"))
        hasher.update(b"\n")
    return hasher.hexdigest()


class RunArtifactStore:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir.resolve()
        self.logs_dir = self.run_dir / LOGS_DIR_NAME
        self.native_dir = self.run_dir / "native"
        self.plan_path = self.run_dir / PLAN_FILENAME
        self.results_path = self.run_dir / RESULTS_FILENAME
        self.receipt_path = self.run_dir / RECEIPT_FILENAME
        self.report_md_path = self.run_dir / REPORT_MD_FILENAME
        self.junit_path = self.run_dir / JUNIT_FILENAME

    def prepare(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.native_dir.mkdir(parents=True, exist_ok=True)

    def log_paths_for(self, test_id: str) -> tuple[Path, Path]:
        stem = safe_artifact_stem(test_id)
        return self.logs_dir / f"{stem}.stdout.log", self.logs_dir / f"{stem}.stderr.log"

    def native_junit_path_for(self, test_id: str) -> Path:
        stem = safe_artifact_stem(test_id)
        return self.native_dir / f"{stem}.junit.xml"

    def relative_label(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.run_dir).as_posix()
        except ValueError as exc:
            raise ValidationError(f"Artifact path escapes run directory: {path}") from exc
