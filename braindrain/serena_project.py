"""Seed Serena's project config with the languages a project really uses.

Serena picks one language server by counting files, including gitignored ones such as
vendored packages. In a Python repo with a large ignored JavaScript tree it picks
TypeScript, and every symbol lookup then returns an empty list instead of an error.
"""

from __future__ import annotations

import os
import subprocess
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from braindrain.repo_stats import _DEFAULT_SKIP_DIRS

_MAX_LANGUAGES = 2
_MIN_SHARE = 0.2

_LANGUAGE_BY_SUFFIX = {
    ".c": "cpp",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".dart": "dart",
    ".ex": "elixir",
    ".exs": "elixir",
    ".go": "go",
    ".h": "cpp",
    ".hpp": "cpp",
    ".java": "java",
    ".js": "typescript",
    ".jsx": "typescript",
    ".kt": "kotlin",
    ".lua": "lua",
    ".mjs": "typescript",
    ".php": "php",
    ".py": "python",
    ".rb": "ruby",
    ".rs": "rust",
    ".scala": "scala",
    ".svelte": "svelte",
    ".swift": "swift",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".vue": "vue",
    ".zig": "zig",
}


def find_project_root(path: Path) -> Path:
    """Nearest ancestor Serena's ``--project-from-cwd`` would activate, else ``path``."""
    for candidate in (path, *path.parents):
        if (candidate / ".serena" / "project.yml").is_file() or (candidate / ".git").exists():
            return candidate
    return path


def _iter_file_names(root: Path) -> Iterator[str]:
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        listed = None
    if listed is not None and listed.returncode == 0:
        yield from (name for name in listed.stdout.split("\0") if name)
        return
    for _dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _DEFAULT_SKIP_DIRS and not d.startswith(".")]
        yield from filenames


def detect_languages(root: Path) -> list[str]:
    """Return Serena language ids for ``root``, most common first."""
    counts = Counter(
        language
        for name in _iter_file_names(root)
        if (language := _LANGUAGE_BY_SUFFIX.get(Path(name).suffix.lower()))
    )
    total = sum(counts.values())
    return [
        language
        for language, count in counts.most_common(_MAX_LANGUAGES)
        if count / total >= _MIN_SHARE
    ]


def _configured_languages(config_path: Path) -> list[str] | None:
    try:
        data: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    configured = data.get("language_servers", data.get("languages"))
    return [str(item) for item in configured] if isinstance(configured, list) else []


def ensure_serena_project(root: Path) -> str | None:
    """Create ``.serena/project.yml`` when absent; never edit an existing one.

    Returns a warning when an existing config leaves out the main language.
    """
    languages = detect_languages(root)
    if not languages:
        return None

    config_path = root / ".serena" / "project.yml"
    if not config_path.exists():
        config_path.parent.mkdir(exist_ok=True)
        content = yaml.safe_dump(
            {"project_name": root.name, "language_servers": languages}, sort_keys=False
        )
        with config_path.open("x", encoding="utf-8") as handle:
            handle.write(content)
        return None

    configured = _configured_languages(config_path)
    main = languages[0]
    # Alternatives share the prefix, e.g. python_pyrefly or typescript_vts.
    if configured is not None and any(c == main or c.startswith(f"{main}_") for c in configured):
        return None
    return (
        f"{config_path} has language_servers={configured or []}, but this project is mainly "
        f"{main}. Add '{main}' there, or delete the file to have it regenerated."
    )
