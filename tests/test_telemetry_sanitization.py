"""Regression tests for telemetry sanitization and redaction."""

from __future__ import annotations

from pathlib import Path

import pytest

from braindrain.telemetry import TelemetrySession


def _session(tmp_path: Path) -> TelemetrySession:
    return TelemetrySession(log_file=tmp_path / "session.jsonl")


def test_redacts_user_paths(tmp_path: Path) -> None:
    session = _session(tmp_path)
    result = session.sanitize("/Users/ettienne/.braindrain/secret.json")
    assert result == "/Users/[REDACTED_PATH]"


def test_redacts_api_keys_and_cloud_tokens(tmp_path: Path) -> None:
    session = _session(tmp_path)
    slack_token = "-".join(("xoxb", "0" * 10, "0" * 13, "z" * 11))
    payload = {
        "openai": "sk-" + ("a" * 32),
        "aws": "AKIA" + ("A" * 16),
        "slack": slack_token,
    }
    sanitized = session.sanitize(payload)
    assert sanitized["openai"] == "[REDACTED_KEY]"
    assert sanitized["aws"] == "[REDACTED_KEY]"
    assert sanitized["slack"] == "[REDACTED_KEY]"


def test_redacts_generic_secret_assignments(tmp_path: Path) -> None:
    session = _session(tmp_path)
    raw = 'config api_key="super-secret-value" and password: hunter2'
    sanitized = session.sanitize(raw)
    assert "super-secret-value" not in sanitized
    assert "hunter2" not in sanitized
    assert "[REDACTED_SECRET]" in sanitized


def test_redacts_sensitive_dict_keys_without_touching_telemetry_fields(tmp_path: Path) -> None:
    session = _session(tmp_path)
    payload = {
        "tokens_saved_est": 42,
        "tokens_in_raw_est": 100,
        "api_key": "abc123",
        "nested": {"access_token": "tok_live_abc"},
    }
    sanitized = session.sanitize(payload)
    assert sanitized["tokens_saved_est"] == 42
    assert sanitized["tokens_in_raw_est"] == 100
    assert sanitized["api_key"] == "[REDACTED_SECRET]"
    assert sanitized["nested"]["access_token"] == "[REDACTED_SECRET]"


def test_sanitizes_dict_keys_and_tuples(tmp_path: Path) -> None:
    session = _session(tmp_path)
    openai_key = "sk-" + ("a" * 32)
    payload = {
        "/Users/ettienne/project": (openai_key, "ok"),
        "items": [("password", "secret123")],
    }
    sanitized = session.sanitize(payload)
    assert "/Users/[REDACTED_PATH]" in sanitized
    assert sanitized["items"][0][1] == "[REDACTED_SECRET]"


def test_record_persists_sanitized_jsonl(tmp_path: Path) -> None:
    session = _session(tmp_path)
    session.record(
        tool_name="route_output",
        raw_text="x" * 40,
        actual_text="y" * 10,
        meta={"path": "/Users/ettienne/.env", "api_key": "abc123"},
    )
    line = session.log_file.read_text(encoding="utf-8").strip()
    assert "/Users/ettienne/.env" not in line
    assert "abc123" not in line
    assert "[REDACTED_PATH]" in line
    assert "[REDACTED_SECRET]" in line


def test_redacts_non_string_values_under_sensitive_keys(tmp_path: Path) -> None:
    sanitized = _session(tmp_path).sanitize(
        {
            "password": 12345,
            "credentials": {"user": "bob", "value": "opensesame"},
            "api_key": ["abc", "def"],
            "pairs": [("token", 987)],
            "secret": None,
            "auth_token": False,
            "saved_tokens": 7,
        }
    )
    assert sanitized["password"] == "[REDACTED_SECRET]"
    assert sanitized["credentials"] == "[REDACTED_SECRET]"
    assert sanitized["api_key"] == "[REDACTED_SECRET]"
    assert sanitized["pairs"] == [("token", "[REDACTED_SECRET]")]
    assert sanitized["secret"] is None
    assert sanitized["auth_token"] is False
    assert sanitized["saved_tokens"] == 7


@pytest.mark.parametrize(
    "prefix",
    ["ghp_", "gho_", "ghs_", "github_pat_", "glpat-", "npm_", "sk_live_", "rk_test_"],
)
def test_redacts_code_host_and_payment_keys(tmp_path: Path, prefix: str) -> None:
    # Built at runtime so secret scanners don't flag this file.
    key = prefix + "a1B2" * 12
    session = _session(tmp_path)
    assert session.sanitize(f"pushed with {key} ok") == "pushed with [REDACTED_KEY] ok"
    plain = f"the {prefix} prefix alone is fine"
    assert session.sanitize(plain) == plain
