"""Resolve plan file paths from repo-relative sources."""

from __future__ import annotations

from pathlib import Path

PLAN_FOLDERS = (".cursor/plans", ".codex/plans", "plans")


class PlanPathError(ValueError):
    """A plan path that is malformed or resolves outside the repo root."""


def resolve_within_root(repo_root: Path, candidate: Path) -> Path:
    """Resolve ``candidate`` (following symlinks) and require it to stay in ``repo_root``."""
    root = repo_root.resolve()
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise PlanPathError(f"Invalid plan path: {candidate}") from exc
    if not resolved.is_relative_to(root):
        raise PlanPathError(f"Plan path is outside the repo root: {candidate}")
    return resolved


def resolve_plan_path(repo_root: Path, source: str) -> Path:
    """Return plan file path, trying IDE plan dirs when the direct path is missing.

    Raises ``PlanPathError`` when the source, or the file it would fall back to,
    resolves outside ``repo_root``.
    """
    root = repo_root.resolve()
    rel = source.lstrip("/")
    direct = resolve_within_root(root, root / rel)
    if direct.is_file():
        return direct
    name = Path(rel).name
    for folder in PLAN_FOLDERS:
        candidate = root / folder / name
        if candidate.is_file():
            return resolve_within_root(root, candidate)
    return direct
