"""Git change collection for change-aware TestTube planning.

All git invocations are explicit argv calls (no shell), bounded by timeouts,
and fail closed: any missing repository, unresolvable ref, or failed git
command is reported so the planner can conservatively fall back to the full
suite instead of silently skipping tests.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

GIT_TIMEOUT_SECONDS = 30.0

_DIFF_STATUS_LABELS = {
    "A": "added",
    "M": "modified",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "modified",
    "U": "modified",
}


def normalize_posix_path(path: str) -> str:
    """Normalize a path to slash-separated project-relative form."""
    value = str(path).strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    while "//" in value:
        value = value.replace("//", "/")
    return value.rstrip("/")


@dataclass(frozen=True)
class GitChange:
    """One changed path, recording rename sources and working-tree provenance."""

    path: str
    status: str
    old_path: str = ""
    source: str = "diff"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": self.path,
            "status": self.status,
            "source": self.source,
        }
        if self.old_path:
            data["old_path"] = self.old_path
        return data


@dataclass(frozen=True)
class GitDiffResult:
    """Resolved git refs plus committed, renamed, dirty, and untracked changes."""

    ok: bool
    base_ref: str
    head_ref: str
    base_sha: str
    head_sha: str
    comparison_method: str
    changes: tuple[GitChange, ...] = ()
    error: str = ""
    repo_root: str = ""
    project_root: str = ""
    project_prefix: str = ""

    @property
    def available(self) -> bool:
        return self.ok

    @property
    def changed_files(self) -> tuple[str, ...]:
        paths: set[str] = set()
        for change in self.changes:
            if change.path:
                paths.add(change.path)
            if change.old_path:
                paths.add(change.old_path)
        return tuple(sorted(paths))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "base_ref": self.base_ref,
            "head_ref": self.head_ref,
            "base_sha": self.base_sha,
            "head_sha": self.head_sha,
            "comparison_method": self.comparison_method,
            "changed_files": list(self.changed_files),
            "changes": [change.to_dict() for change in self.changes],
            "error": self.error,
            "repo_root": self.repo_root,
            "project_root": self.project_root,
            "project_prefix": self.project_prefix,
        }


def _run_git(git_exe: str, cwd: Path, args: list[str], timeout: float = GIT_TIMEOUT_SECONDS) -> tuple[int, str, str]:
    try:
        completed = subprocess.run(
            [git_exe, "-C", str(cwd), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return completed.returncode, completed.stdout, completed.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, "", str(exc)


def _resolve_commit(git_exe: str, cwd: Path, ref: str) -> tuple[str, str]:
    rc, out, err = _run_git(git_exe, cwd, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    if rc == 0 and out.strip():
        return out.strip(), ""
    detail = (err or out).strip().splitlines()
    suffix = f": {detail[0]}" if detail else ""
    return "", f"cannot resolve ref {ref!r}{suffix}"


def _project_prefix_and_converter(repo_root: Path, project_root: Path):
    try:
        rel = project_root.resolve().relative_to(repo_root.resolve())
        prefix = "" if rel.as_posix() in ("", ".") else rel.as_posix().strip("/")
    except ValueError:
        prefix = ""

    def convert(raw_path: str) -> str:
        normalized = normalize_posix_path(raw_path)
        if prefix:
            if normalized == prefix:
                return ""
            if normalized.startswith(prefix + "/"):
                return normalized[len(prefix) + 1 :]
        return normalized

    return prefix, convert


def _parse_name_status(output: str, convert) -> list[GitChange]:
    changes: list[GitChange] = []
    for raw_line in output.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        code = parts[0].strip()
        letter = code[:1].upper()
        if letter in ("R", "C"):
            if len(parts) < 3:
                continue
            old_path = convert(parts[1])
            new_path = convert(parts[2])
            changes.append(
                GitChange(
                    path=new_path,
                    old_path=old_path,
                    status="renamed" if letter == "R" else "copied",
                    source="diff",
                )
            )
        else:
            path = convert(parts[1])
            changes.append(
                GitChange(
                    path=path,
                    status=_DIFF_STATUS_LABELS.get(letter, "modified"),
                    source="diff",
                )
            )
    return changes


def _parse_working_tree_status(output: str, convert) -> list[GitChange]:
    changes: list[GitChange] = []
    for raw_line in output.splitlines():
        line = raw_line.rstrip("\r\n")
        if len(line) < 4:
            continue
        xy = line[:2]
        rest = line[3:]
        if xy == "??":
            path = convert(rest)
            if path:
                changes.append(GitChange(path=path, status="untracked", source="untracked"))
            continue
        if ("R" in xy or "C" in xy) and " -> " in rest:
            old_raw, new_raw = rest.split(" -> ", 1)
            old_path = convert(old_raw)
            new_path = convert(new_raw)
            changes.append(
                GitChange(
                    path=new_path,
                    old_path=old_path,
                    status="renamed" if "R" in xy else "copied",
                    source="working_tree",
                )
            )
            continue
        path = convert(rest)
        if not path:
            continue
        if "D" in xy:
            status = "deleted"
        elif "A" in xy:
            status = "added"
        else:
            status = "modified"
        changes.append(GitChange(path=path, status=status, source="working_tree"))
    return changes


def collect_git_diff(
    project_root: Path | str,
    base: str | None = None,
    head: str | None = None,
    include_working_tree: bool = True,
) -> GitDiffResult:
    """Collect committed and working-tree changes between base and head refs.

    Omitted refs default to ``HEAD``. ``base`` and ``head`` are resolved to
    commit SHAs and recorded alongside the exact comparison commands used.
    """
    root = Path(project_root).resolve()
    base_ref = (base or "HEAD").strip() or "HEAD"
    head_ref = (head or "HEAD").strip() or "HEAD"

    git_exe = shutil.which("git")
    if not git_exe:
        return GitDiffResult(
            ok=False,
            base_ref=base_ref,
            head_ref=head_ref,
            base_sha="",
            head_sha="",
            comparison_method="unavailable: git executable not found",
            error="git executable not found",
            project_root=str(root),
        )

    if not root.is_dir():
        return GitDiffResult(
            ok=False,
            base_ref=base_ref,
            head_ref=head_ref,
            base_sha="",
            head_sha="",
            comparison_method="unavailable: project root is not a directory",
            error=f"project root is not a directory: {root}",
            project_root=str(root),
        )

    rc, out, err = _run_git(git_exe, root, ["rev-parse", "--is-inside-work-tree"])
    if rc != 0 or out.strip().lower() != "true":
        detail = (err or out).strip().splitlines()
        suffix = f": {detail[0]}" if detail else ""
        return GitDiffResult(
            ok=False,
            base_ref=base_ref,
            head_ref=head_ref,
            base_sha="",
            head_sha="",
            comparison_method="unavailable: not a git repository",
            error=f"not a git repository: {root}{suffix}",
            project_root=str(root),
        )

    rc, out, _ = _run_git(git_exe, root, ["rev-parse", "--show-toplevel"])
    repo_root = Path(out.strip()).resolve() if rc == 0 and out.strip() else root
    prefix, convert = _project_prefix_and_converter(repo_root, root)

    base_sha, base_error = _resolve_commit(git_exe, root, base_ref)
    head_sha, head_error = _resolve_commit(git_exe, root, head_ref)
    if base_error or head_error:
        error = base_error or head_error
        if base_error and head_error and base_error != head_error:
            error = f"{base_error}; {head_error}"
        return GitDiffResult(
            ok=False,
            base_ref=base_ref,
            head_ref=head_ref,
            base_sha=base_sha,
            head_sha=head_sha,
            comparison_method=(
                f"git diff --name-status -M {base_ref}..{head_ref} unavailable "
                "(ref resolution failed)"
            ),
            error=error,
            repo_root=str(repo_root),
            project_root=str(root),
            project_prefix=prefix,
        )

    diff_args = ["-c", "core.quotepath=false", "diff", "--name-status", "-M", f"{base_sha}..{head_sha}"]
    rc, diff_out, diff_err = _run_git(git_exe, root, diff_args)
    if rc != 0:
        detail = (diff_err or diff_out).strip().splitlines()
        suffix = f": {detail[0]}" if detail else ""
        return GitDiffResult(
            ok=False,
            base_ref=base_ref,
            head_ref=head_ref,
            base_sha=base_sha,
            head_sha=head_sha,
            comparison_method=f"git diff --name-status -M {base_sha}..{head_sha} failed",
            error=f"git diff failed{suffix}",
            repo_root=str(repo_root),
            project_root=str(root),
            project_prefix=prefix,
        )

    changes = _parse_name_status(diff_out, convert)
    method_parts = [f"git diff --name-status -M {base_sha}..{head_sha}"]
    error = ""
    if include_working_tree:
        status_args = [
            "-c",
            "core.quotepath=false",
            "status",
            "--porcelain",
            "--untracked-files=all",
        ]
        rc_status, status_out, status_err = _run_git(git_exe, root, status_args)
        method_parts.append("git status --porcelain --untracked-files=all")
        if rc_status != 0:
            detail = (status_err or status_out).strip().splitlines()
            suffix = f": {detail[0]}" if detail else ""
            error = f"git status failed{suffix}"
        else:
            changes.extend(_parse_working_tree_status(status_out, convert))

    deduped: dict[tuple[str, str, str, str], GitChange] = {}
    for change in changes:
        if not change.path and not change.old_path:
            continue
        key = (change.path, change.old_path, change.status, change.source)
        deduped[key] = change
    ordered_changes = tuple(
        sorted(deduped.values(), key=lambda item: (item.path, item.old_path, item.status, item.source))
    )

    return GitDiffResult(
        ok=not error,
        base_ref=base_ref,
        head_ref=head_ref,
        base_sha=base_sha,
        head_sha=head_sha,
        comparison_method=" + ".join(method_parts),
        changes=ordered_changes,
        error=error,
        repo_root=str(repo_root),
        project_root=str(root),
        project_prefix=prefix,
    )


def read_file_at_ref(project_root: Path | str, ref: str, rel_path: str) -> str | None:
    """Return the text of a project-relative file at a git ref, or None."""
    root = Path(project_root).resolve()
    git_exe = shutil.which("git")
    if not git_exe or not ref:
        return None
    normalized = normalize_posix_path(rel_path)
    if not normalized:
        return None
    rc, out, _ = _run_git(git_exe, root, ["rev-parse", "--show-toplevel"])
    repo_root = Path(out.strip()).resolve() if rc == 0 and out.strip() else root
    # Compute the repo-relative path for git show.
    try:
        rel = root.relative_to(repo_root)
        prefix = "" if rel.as_posix() in ("", ".") else rel.as_posix().strip("/")
    except ValueError:
        prefix = ""
    repo_rel = f"{prefix}/{normalized}" if prefix else normalized
    rc, content, _ = _run_git(
        git_exe,
        repo_root,
        ["-c", "core.quotepath=false", "show", f"{ref}:{repo_rel}"],
        timeout=15.0,
    )
    if rc != 0:
        return None
    return content


# Convenience aliases for callers using either naming style.
get_git_diff = collect_git_diff
diff_git_changes = collect_git_diff
