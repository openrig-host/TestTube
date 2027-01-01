"""Change-aware impact mapping from git changes to manifest tests and contracts."""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from testtube.adapt.git_diff import (
    GitDiffResult,
    normalize_posix_path,
    read_file_at_ref,
)
from testtube.models import Manifest, Policy

DEFAULT_FALLBACK_GLOBS: tuple[str, ...] = (
    "CMakeLists.txt",
    "*/CMakeLists.txt",
    "CMakePresets.json",
    "*/CMakePresets.json",
    "pyproject.toml",
    "*/pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Makefile",
    "GNUmakefile",
    "meson.build",
    "build.gradle",
    "build.gradle.kts",
    "Cargo.toml",
    ".github/workflows/*",
)
DEFAULT_FALLBACK_PREFIXES: tuple[str, ...] = (".github/workflows/",)
MANDATORY_TAGS: tuple[str, ...] = ("smoke", "critical")


def path_matches_declared(changed_path: str, declared_path: str) -> bool:
    """Match an exact file or a directory prefix using normalized POSIX slashes."""
    changed = normalize_posix_path(changed_path)
    declared = normalize_posix_path(declared_path)
    if not changed or not declared:
        return False
    if changed == declared:
        return True
    return changed.startswith(declared + "/")


def map_changed_paths_to_tests(manifest: Manifest, changed_files: tuple[str, ...] | list[str]) -> dict[str, tuple[str, ...]]:
    """Map each test ID to the changed files matching its declared paths."""
    ordered_changes = tuple(sorted(set(normalize_posix_path(path) for path in changed_files if path)))
    matches: dict[str, tuple[str, ...]] = {}
    for test_def in sorted(manifest.tests, key=lambda item: item.id):
        matched: list[str] = []
        for changed in ordered_changes:
            if any(path_matches_declared(changed, declared) for declared in test_def.paths):
                matched.append(changed)
        if matched:
            matches[test_def.id] = tuple(sorted(set(matched)))
    return matches


def _prefix_matches(path: str, prefix: str) -> bool:
    normalized_prefix = normalize_posix_path(prefix)
    if not normalized_prefix:
        return False
    normalized_path = normalize_posix_path(path)
    return normalized_path == normalized_prefix or normalized_path.startswith(normalized_prefix + "/")


def _dedup(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return tuple(result)


def _effective_fallback_patterns(
    manifest: Manifest,
    extra_globs: tuple[str, ...] | list[str] | None,
    extra_prefixes: tuple[str, ...] | list[str] | None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    globs = _dedup(
        list(DEFAULT_FALLBACK_GLOBS)
        + list(manifest.fallback_globs)
        + list(extra_globs or ())
    )
    prefixes = _dedup(
        list(DEFAULT_FALLBACK_PREFIXES)
        + list(manifest.fallback_prefixes)
        + list(extra_prefixes or ())
    )
    return globs, prefixes


def _matches_global_fallback(path: str, globs: tuple[str, ...], prefixes: tuple[str, ...]) -> bool:
    normalized = normalize_posix_path(path)
    if not normalized:
        return False
    if any(fnmatch.fnmatchcase(normalized, pattern) for pattern in globs):
        return True
    return any(_prefix_matches(normalized, prefix) for prefix in prefixes)


def _relative_project_path(path_value: str | Path | None, project_root: Path | None) -> str:
    if not path_value:
        return ""
    raw = Path(str(path_value))
    candidates: list[Path] = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        if project_root is not None:
            candidates.append(Path(project_root) / raw)
        candidates.append(raw)
    if project_root is not None:
        root = Path(project_root).resolve()
        for candidate in candidates:
            try:
                return candidate.resolve().relative_to(root).as_posix()
            except (ValueError, OSError):
                continue
    return normalize_posix_path(str(path_value))


def _looks_like_manifest(path: str) -> bool:
    base = normalize_posix_path(path).rsplit("/", 1)[-1].lower()
    return base in {"testtube.manifest.json", "manifest.json"} or base.endswith(".manifest.json")


def _looks_like_policy(path: str) -> bool:
    base = normalize_posix_path(path).rsplit("/", 1)[-1].lower()
    if base in {"testtube.policy.json", "policy.json"} or base.endswith(".policy.json"):
        return True
    return base.startswith("testtube.") and "policy" in base and base.endswith(".json")


def _read_base_manifest_tests(
    diff: GitDiffResult,
    project_root: Path | None,
    manifest_rel: str,
) -> dict[str, bool] | None:
    if not diff.ok or not diff.base_sha or not manifest_rel:
        return None
    root = project_root or (Path(diff.project_root) if diff.project_root else None)
    if root is None:
        return None
    text = read_file_at_ref(root, diff.base_sha, manifest_rel)
    if text is None:
        return None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    tests_raw = raw.get("tests")
    if not isinstance(tests_raw, list):
        return None
    base_tests: dict[str, bool] = {}
    for entry in tests_raw:
        if not isinstance(entry, dict):
            continue
        test_id = entry.get("id")
        if not isinstance(test_id, str) or not test_id:
            continue
        enabled = entry.get("enabled", True)
        base_tests[test_id] = enabled if isinstance(enabled, bool) else True
    return base_tests


def _detect_deleted_or_disabled_tests(
    manifest: Manifest,
    diff: GitDiffResult,
    project_root: Path | None,
    manifest_rel: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    base_tests = _read_base_manifest_tests(diff, project_root, manifest_rel)
    if base_tests is None:
        return (), ()
    head_tests = manifest.test_map()
    deleted = tuple(sorted(test_id for test_id in base_tests if test_id not in head_tests))
    disabled: list[str] = []
    for test_id, was_enabled in base_tests.items():
        head_test = head_tests.get(test_id)
        if head_test is not None and was_enabled and not head_test.enabled:
            disabled.append(test_id)
    return deleted, tuple(sorted(disabled))


def _coverage_gaps(manifest: Manifest) -> tuple[str, ...]:
    covered: set[str] = set()
    for test_def in manifest.tests:
        if test_def.enabled:
            covered.update(test_def.contracts)
    return tuple(sorted(contract.id for contract in manifest.contracts if contract.id not in covered))


def _affected_contracts(
    manifest: Manifest,
    changed_files: tuple[str, ...],
    matches: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    affected: set[str] = set()
    test_map = manifest.test_map()
    for test_id, matched in matches.items():
        if not matched:
            continue
        test_def = test_map.get(test_id)
        if test_def is not None:
            affected.update(test_def.contracts)
    for contract in manifest.contracts:
        owner = normalize_posix_path(contract.owner)
        if not owner:
            continue
        for changed in changed_files:
            if path_matches_declared(changed, owner):
                affected.add(contract.id)
                break
    return tuple(sorted(affected))


@dataclass(frozen=True)
class ImpactResult:
    """Outcome of mapping a git diff onto manifest tests and contracts."""

    fallback_reason: str
    changed_files: tuple[str, ...]
    matched_paths: dict[str, tuple[str, ...]]
    coverage_gaps: tuple[str, ...]
    affected_contracts: tuple[str, ...]
    unmapped_files: tuple[str, ...]
    deleted_tests: tuple[str, ...]
    disabled_tests: tuple[str, ...]
    diff: GitDiffResult

    @property
    def has_fallback(self) -> bool:
        return bool(self.fallback_reason)

    def matched_for(self, test_id: str) -> tuple[str, ...]:
        return self.matched_paths.get(test_id, ())

    def summary(self) -> dict[str, Any]:
        return {
            "base_ref": self.diff.base_ref,
            "head_ref": self.diff.head_ref,
            "base_sha": self.diff.base_sha,
            "head_sha": self.diff.head_sha,
            "comparison_method": self.diff.comparison_method,
            "changed_files": list(self.changed_files),
            "changes": [change.to_dict() for change in self.diff.changes],
            "fallback_reason": self.fallback_reason,
            "fallback": bool(self.fallback_reason),
            "coverage_gaps": list(self.coverage_gaps),
            "affected_contracts": list(self.affected_contracts),
            "unmapped_files": list(self.unmapped_files),
            "deleted_tests": list(self.deleted_tests),
            "disabled_tests": list(self.disabled_tests),
            "git_ok": self.diff.ok,
            "git_error": self.diff.error,
        }


def analyze_impact(
    manifest: Manifest,
    diff: GitDiffResult,
    policy: Policy | None = None,
    manifest_path: str | Path | None = None,
    policy_path: str | Path | None = None,
    project_root: Path | str | None = None,
    fallback_globs: tuple[str, ...] | list[str] | None = None,
    fallback_prefixes: tuple[str, ...] | list[str] | None = None,
) -> ImpactResult:
    """Analyze changes conservatively, recording any full-suite fallback trigger."""
    root: Path | None = None
    if project_root is not None:
        root = Path(project_root).resolve()
    elif manifest.source_path:
        root = Path(manifest.source_path).resolve().parent
    elif diff.project_root:
        root = Path(diff.project_root)

    changed_files = diff.changed_files
    matches = map_changed_paths_to_tests(manifest, changed_files)

    mapped_by_any_test = set()
    for test_def in manifest.tests:
        for changed in changed_files:
            if any(path_matches_declared(changed, declared) for declared in test_def.paths):
                mapped_by_any_test.add(changed)
    unmapped_files = tuple(sorted(path for path in changed_files if path not in mapped_by_any_test))

    manifest_rel = _relative_project_path(manifest_path or manifest.source_path or "", root)
    policy_rel = _relative_project_path(policy_path or (policy.source_path if policy else "") or "", root)
    if not manifest_rel:
        manifest_rel = ""
    if not policy_rel:
        policy_rel = ""

    deleted_tests: tuple[str, ...] = ()
    disabled_tests: tuple[str, ...] = ()
    fallback_reason = ""

    if not diff.ok:
        detail = diff.error or "git diff unavailable"
        fallback_reason = f"git history unavailable: {detail}"
    else:
        deleted_tests, disabled_tests = _detect_deleted_or_disabled_tests(
            manifest, diff, root, manifest_rel
        )
        if deleted_tests or disabled_tests:
            details: list[str] = []
            if deleted_tests:
                details.append(f"deleted test(s): {', '.join(deleted_tests)}")
            if disabled_tests:
                details.append(f"disabled test(s): {', '.join(disabled_tests)}")
            fallback_reason = "test manifest changed between base and head (" + "; ".join(details) + ")"
        else:
            changed_manifest_hits = [
                path
                for path in changed_files
                if (manifest_rel and path == manifest_rel) or _looks_like_manifest(path)
            ]
            changed_policy_hits = [
                path
                for path in changed_files
                if (policy_rel and path == policy_rel) or _looks_like_policy(path)
            ]
            globs, prefixes = _effective_fallback_patterns(manifest, fallback_globs, fallback_prefixes)
            changed_global_hits = [
                path for path in changed_files if _matches_global_fallback(path, globs, prefixes)
            ]
            if changed_manifest_hits:
                fallback_reason = f"manifest file changed: {changed_manifest_hits[0]}"
            elif changed_policy_hits:
                fallback_reason = f"policy file changed: {changed_policy_hits[0]}"
            elif changed_global_hits:
                fallback_reason = f"global build/config file changed: {changed_global_hits[0]}"
            elif unmapped_files:
                fallback_reason = (
                    "unmapped changed file(s) not covered by any declared test path: "
                    + ", ".join(unmapped_files)
                )

    return ImpactResult(
        fallback_reason=fallback_reason,
        changed_files=changed_files,
        matched_paths=matches,
        coverage_gaps=_coverage_gaps(manifest),
        affected_contracts=_affected_contracts(manifest, changed_files, matches),
        unmapped_files=unmapped_files,
        deleted_tests=deleted_tests,
        disabled_tests=disabled_tests,
        diff=diff,
    )


compute_impact = analyze_impact
