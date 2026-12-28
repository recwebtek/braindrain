"""Every place that states the version must agree with VERSION."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(
    ("path", "pattern"),
    [
        ("pyproject.toml", r'^version = "([^"]+)"'),
        ("uv.lock", r'^name = "braindrain"\nversion = "([^"]+)"'),
        ("config/hub_config.yaml", r'^version: "([^"]+)"'),
        ("config/hub_config.yaml", r"^# Version: (\S+)"),
        ("braindrain/__init__.py", r'^__version__ = "([^"]+)"'),
        ("README.md", r"^\*\*Version:\*\* V(\S+)"),
        ("CHANGELOG.md", r"^## \[([^\]]+)\]"),
    ],
)
def test_version_strings_agree(path: str, pattern: str) -> None:
    match = re.search(pattern, (ROOT / path).read_text(encoding="utf-8"), re.MULTILINE)
    assert match, f"no version found in {path}"
    assert match[1] == VERSION
