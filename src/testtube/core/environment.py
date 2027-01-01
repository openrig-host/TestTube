"""Git, platform, toolchain, and capability snapshot collection."""

from __future__ import annotations

import glob
import hashlib
import os
import platform
import shutil
import subprocess
from pathlib import Path

from testtube import __version__
from testtube.constants import VS_CMAKE_CANDIDATE_PATTERNS
from testtube.models import EnvironmentSnapshot


def _run_quick(argv: list[str], cwd: Path | None = None, timeout: float = 10.0) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return completed.returncode, completed.stdout
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def find_tool_executable(name: str) -> str | None:
    """Locate a CLI tool on PATH or in standard Visual Studio CMake directories on Windows."""
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt" and name in {"cmake", "ctest", "ninja"}:
        exe = f"{name}.exe"
        for pattern in VS_CMAKE_CANDIDATE_PATTERNS:
            for directory in sorted(glob.glob(pattern), reverse=True):
                candidate = Path(directory) / exe
                if candidate.is_file():
                    return str(candidate)
    return None


def find_ctest_executable() -> str | None:
    return find_tool_executable("ctest")


def _tool_version(exe: str | None) -> str:
    if not exe:
        return ""
    rc, output = _run_quick([exe, "--version"])
    if rc != 0:
        return ""
    first_line = output.strip().splitlines()
    return first_line[0].strip() if first_line else ""


def detect_capabilities(
    project_root: Path,
    build_dir: Path | None = None,
    extra_capabilities: tuple[str, ...] = (),
) -> tuple[str, ...]:
    caps: set[str] = {"python"}
    if shutil.which("git"):
        caps.add("git")
    if find_tool_executable("cmake"):
        caps.add("cmake")
    if find_ctest_executable():
        caps.add("ctest")
    if build_dir is not None and build_dir.is_dir():
        caps.add("native-build")
    elif (project_root / "build").is_dir():
        caps.add("native-build")
    for cap in extra_capabilities:
        if cap.strip():
            caps.add(cap.strip())
    return tuple(sorted(caps))


def capture_environment(
    project_root: Path,
    build_dir: Path | None = None,
    extra_capabilities: tuple[str, ...] = (),
) -> EnvironmentSnapshot:
    resolved_root = project_root.resolve()
    git_exe = shutil.which("git")
    is_git_repo = False
    head_sha = "unknown"
    branch = "unknown"
    tree_dirty = False
    git_status_ok = False
    dirty_files: list[str] = []
    diff_hash = hashlib.sha256(b"").hexdigest()

    if git_exe:
        rc, inside = _run_quick([git_exe, "-C", str(resolved_root), "rev-parse", "--is-inside-work-tree"])
        if rc == 0 and inside.strip().lower() == "true":
            is_git_repo = True
            rc_sha, sha_out = _run_quick([git_exe, "-C", str(resolved_root), "rev-parse", "HEAD"])
            if rc_sha == 0 and sha_out.strip():
                head_sha = sha_out.strip()
            rc_br, br_out = _run_quick([git_exe, "-C", str(resolved_root), "rev-parse", "--abbrev-ref", "HEAD"])
            if rc_br == 0 and br_out.strip():
                branch = br_out.strip()
            rc_st, st_out = _run_quick([git_exe, "-C", str(resolved_root), "status", "--porcelain"])
            git_status_ok = rc_st == 0
            if git_status_ok:
                lines = [line.rstrip() for line in st_out.splitlines() if line.strip()]
                tree_dirty = bool(lines)
                dirty_files = [line[3:].strip() if len(line) > 3 else line for line in lines]
            _, diff_out = _run_quick([git_exe, "-C", str(resolved_root), "diff"])
            _, cached_out = _run_quick([git_exe, "-C", str(resolved_root), "diff", "--cached"])
            hasher = hashlib.sha256()
            hasher.update(st_out.encode("utf-8", errors="replace"))
            hasher.update(b"\n---\n")
            hasher.update(diff_out.encode("utf-8", errors="replace"))
            hasher.update(b"\n---\n")
            hasher.update(cached_out.encode("utf-8", errors="replace"))
            diff_hash = hasher.hexdigest()

    tool_versions: dict[str, str] = {}
    for tool in ("git", "cmake", "ctest"):
        ver = _tool_version(find_tool_executable(tool))
        if ver:
            tool_versions[tool] = ver

    return EnvironmentSnapshot(
        head_sha=head_sha,
        branch=branch,
        tree_dirty=tree_dirty,
        dirty_files=tuple(sorted(dirty_files)),
        diff_hash=diff_hash,
        platform_name=platform.system(),
        machine_arch=platform.machine(),
        python_version=platform.python_version(),
        testtube_version=__version__,
        capabilities=detect_capabilities(resolved_root, build_dir, extra_capabilities),
        is_git_repo=is_git_repo,
        git_status_ok=git_status_ok,
        tool_versions=tool_versions,
    )


def resolve_git_sha(project_root: Path, ref: str) -> str:
    """Resolve a git ref/SHA in project_root; returns ref unchanged if not resolvable."""
    git_exe = shutil.which("git")
    if not git_exe:
        return ref
    rc, out = _run_quick([git_exe, "-C", str(project_root.resolve()), "rev-parse", ref])
    if rc == 0 and out.strip():
        return out.strip()
    return ref
