from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from braindrain import doctor
from braindrain.types import MCPToolConfig


@pytest.fixture
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Resolve executables from a temp dir only."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    def add(name: str, body: str) -> None:
        path = bin_dir / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)

    def resolve(name: str) -> str | None:
        path = bin_dir / name
        return str(path) if path.exists() else None

    monkeypatch.setattr(doctor, "resolve_executable", resolve)
    return add


def test_binary_with_missing_interpreter_is_flagged(fake_bin):
    fake_bin("serena", "#!/no/such/python3.11\nprint('hi')\n")
    (check,) = doctor.check_standalone_binaries()
    assert (check.name, check.status) == ("binary:serena", doctor.WARN)
    assert "missing interpreter /no/such/python3.11" in check.detail
    assert check.fix


def test_absent_standalone_binary_is_not_a_problem(fake_bin):
    assert doctor.check_standalone_binaries() == []


def test_hanging_binary_times_out(fake_bin, monkeypatch):
    monkeypatch.setattr(doctor, "_BINARY_TIMEOUT_S", 0.2)
    fake_bin("slow", "#!/bin/sh\nexec sleep 20\n")
    worked, detail = doctor._run(["slow"], timeout=0.2)
    assert not worked
    assert "did not answer within 0.2s" in detail


@pytest.mark.parametrize(
    ("version", "status"),
    [("v24.9.0", "ok"), ("v22.5.0", "ok"), ("v22.4.1", "fail"), ("v18.20.0", "fail")],
)
def test_node_version(fake_bin, version, status):
    fake_bin("node", f"#!/bin/sh\necho {version}\n")
    assert doctor.check_node().status == status


def test_launchers_are_run_once_and_failures_name_their_users(fake_bin):
    fake_bin("npx", "#!/bin/sh\nexit 3\n")
    tools = [
        MCPToolConfig(name="a", command="npx -y a@1"),
        MCPToolConfig(name="b", command="npx -y b@1"),
        MCPToolConfig(name="remote", command=""),
    ]
    (check,) = doctor.check_launchers(tools)
    assert check.status == doctor.FAIL
    assert "exited with 3" in check.detail and "a, b" in check.detail


def test_deprecated_package_is_flagged():
    command = "npx -y @modelcontextprotocol/server-github@2025.4.8"
    check = doctor.check_deprecated_packages([MCPToolConfig(name="github", command=command)])
    assert check.status == doctor.WARN
    assert "github" in check.detail


def test_state_dir(tmp_path: Path):
    assert doctor.check_state_dir(tmp_path).status == doctor.OK
    assert not (tmp_path / ".braindrain").exists(), "the check must not create it"
    (tmp_path / ".braindrain").write_text("not a directory", encoding="utf-8")
    assert doctor.check_state_dir(tmp_path).status == doctor.FAIL


def test_invalid_config_is_reported_not_raised(fake_bin, tmp_path: Path):
    config = tmp_path / "hub_config.yaml"
    config.write_text("mcp_tools: [{command: x}]\n", encoding="utf-8")
    report = asyncio.run(doctor.run_doctor(config_path=config, project_root=tmp_path))
    assert report["ok"] is False
    assert report["checks"][0]["name"] == "config"
    assert "mcp_tools.0.name" in report["checks"][0]["detail"]


def test_servers_start_only_on_request(monkeypatch, tmp_path: Path):
    started = []

    async def fake_check_servers(tools, cwd):
        started.extend(tools)
        return []

    monkeypatch.setattr(doctor, "check_servers", fake_check_servers)
    monkeypatch.setattr(doctor, "_run", lambda *_args, **_kwargs: (True, "v24.0.0"))
    asyncio.run(doctor.run_doctor(project_root=tmp_path))
    assert not started
    asyncio.run(doctor.run_doctor(project_root=tmp_path, start_servers=True))
    assert started


def test_cli_exit_code_and_json(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(doctor, "_run", lambda *_args, **_kwargs: (False, "broken"))
    assert doctor.main(["--path", str(tmp_path), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["counts"]["fail"] > 0
