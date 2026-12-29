"""Diagnose a braindrain installation.

Binaries are run, not just looked up: a launcher whose interpreter was removed is still
on PATH. Nothing is downloaded unless ``start_servers`` is set.

CLI: ``python -m braindrain.doctor [--path DIR] [--start-servers] [--json]``
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from braindrain.config import Config
from braindrain.exec_path import resolve_executable
from braindrain.mcp_stdio_client import StdioMCPClient
from braindrain.types import MCPToolConfig

OK = "ok"
WARN = "warn"
FAIL = "fail"

_BINARY_TIMEOUT_S = 10.0
# Highest `engines.node` among the pinned packages (context-mode).
_MIN_NODE = (22, 5)
_SANDBOX_IMAGE = "ghcr.io/vndee/sandbox-python-311-bullseye"
_DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "hub_config.yaml"

_DEPRECATED_PACKAGES = {
    "@modelcontextprotocol/server-github": "use GitHub's hosted server, "
    "https://api.githubcopilot.com/mcp/",
}
# Standalone installs of tools braindrain runs through a launcher. A broken one does not
# affect braindrain, but does affect anything else that calls it.
_STANDALONE_BINARIES = ("serena",)


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def _run(argv: list[str], timeout: float = _BINARY_TIMEOUT_S) -> tuple[bool, str]:
    """Run a command; return whether it worked and its output or the reason it did not."""
    executable = resolve_executable(argv[0])
    if executable is None:
        return False, "not found on PATH"
    try:
        done = subprocess.run(
            [executable, *argv[1:]],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"{executable} did not answer within {timeout:g}s"
    except OSError as exc:
        # Also raised when the script exists but its `#!` interpreter does not.
        return False, f"{executable} cannot run: {exc.strerror}{_missing_interpreter(executable)}"
    output = (done.stdout.strip() or done.stderr.strip())[:300]
    if done.returncode != 0:
        return False, f"{executable} exited with {done.returncode}: {output}"
    return True, output


def _missing_interpreter(executable: str) -> str:
    try:
        with open(executable, "rb") as handle:
            first_line = handle.readline(300)
    except OSError:
        return ""
    if not first_line.startswith(b"#!"):
        return ""
    parts = first_line[2:].decode("utf-8", errors="replace").split()
    if parts and not Path(parts[0]).exists():
        return f" (missing interpreter {parts[0]})"
    return ""


def check_node() -> Check:
    worked, output = _run(["node", "--version"])
    wanted = ".".join(map(str, _MIN_NODE))
    fix = f"Install Node.js {wanted} or newer."
    if not worked:
        return Check("node", FAIL, output, fix)
    match = re.match(r"v?(\d+)\.(\d+)", output)
    if match is None:
        return Check("node", WARN, f"unrecognized version: {output}", fix)
    if (int(match[1]), int(match[2])) < _MIN_NODE:
        return Check("node", FAIL, f"{output} is older than {wanted}", fix)
    return Check("node", OK, output)


def check_launchers(tools: list[MCPToolConfig]) -> list[Check]:
    """Run each distinct launcher (npx, uvx, ...) the configured servers need."""
    users: dict[str, list[str]] = {}
    for tool in tools:
        if tool.command:
            users.setdefault(shlex.split(tool.command)[0], []).append(tool.name)
    checks = []
    for launcher, names in users.items():
        worked, output = _run([launcher, "--version"])
        detail = f"{output} (used by {', '.join(names)})"
        fix = "" if worked else f"Install or repair {launcher}."
        checks.append(Check(f"launcher:{launcher}", OK if worked else FAIL, detail, fix))
    return checks


def check_standalone_binaries() -> list[Check]:
    checks = []
    for name in _STANDALONE_BINARIES:
        if resolve_executable(name) is None:
            continue
        worked, output = _run([name, "--help"])
        if worked:
            checks.append(Check(f"binary:{name}", OK, "runs"))
        else:
            fix = f"Reinstall or remove it. braindrain runs its own pinned {name}."
            checks.append(Check(f"binary:{name}", WARN, output, fix))
    return checks


def check_deprecated_packages(tools: list[MCPToolConfig]) -> Check:
    found = [
        (tool.name, package, advice)
        for tool in tools
        for package, advice in _DEPRECATED_PACKAGES.items()
        if package in tool.command
    ]
    if not found:
        return Check("deprecated_packages", OK, "none configured")
    return Check(
        "deprecated_packages",
        WARN,
        "; ".join(f"{name} runs {package}" for name, package, _ in found),
        "; ".join(f"{name}: {advice}" for name, _, advice in found),
    )


def check_state_dir(project_root: Path) -> Check:
    state_dir = project_root / ".braindrain"
    fix = f"Make {state_dir} a directory you can write to."
    if not state_dir.exists():
        if project_root.is_dir() and os.access(project_root, os.W_OK):
            return Check("state_dir", OK, f"{state_dir} does not exist yet and can be created")
        return Check("state_dir", FAIL, f"cannot create {state_dir}", fix)
    try:
        with tempfile.TemporaryFile(dir=state_dir):
            pass
    except OSError as exc:
        return Check("state_dir", FAIL, f"cannot write to {state_dir}: {exc.strerror}", fix)
    return Check("state_dir", OK, f"{state_dir} is writable")


def check_docker() -> Check:
    """Docker is optional: without it, workflow results are summarized locally."""
    fallback = "Workflows still run; results are summarized locally."
    worked, output = _run(["docker", "info", "--format", "{{.ServerVersion}}"])
    if not worked:
        return Check("docker", WARN, output, f"Optional: start Docker. {fallback}")
    has_image, _ = _run(["docker", "image", "inspect", _SANDBOX_IMAGE, "--format", "ok"])
    if not has_image:
        return Check(
            "docker",
            WARN,
            f"running ({output}), but the sandbox image is missing",
            f"Optional: docker pull {_SANDBOX_IMAGE}. {fallback}",
        )
    return Check("docker", OK, f"running ({output})")


async def check_servers(tools: list[MCPToolConfig], cwd: Path) -> list[Check]:
    """Start every configured stdio server. Downloads packages on first use."""
    checks = []
    for tool in tools:
        if not tool.command:
            continue
        client = StdioMCPClient(
            tool.command, env=tool.env, cwd=cwd, startup_timeout_s=tool.startup_timeout_s
        )
        try:
            exposed = await client.list_tools()
        except Exception as exc:
            checks.append(Check(f"server:{tool.name}", FAIL, str(exc), "Check the pinned command."))
        else:
            checks.append(Check(f"server:{tool.name}", OK, f"{len(exposed)} tools"))
    return checks


def _local_checks(config_path: Path, project_root: Path) -> tuple[list[Check], list[MCPToolConfig]]:
    tools: list[MCPToolConfig] = []
    try:
        config = Config(config_path)
    except Exception as exc:
        checks = [Check("config", FAIL, str(exc), f"Fix {config_path}.")]
    else:
        tools = config.mcp_tools
        checks = [Check("config", OK, f"{config_path} (version {config.get('version')})")]
    checks += [
        check_node(),
        *check_launchers(tools),
        *check_standalone_binaries(),
        check_deprecated_packages(tools),
        check_state_dir(project_root),
        check_docker(),
    ]
    return checks, tools


async def run_doctor(
    *,
    config_path: str | Path | None = None,
    project_root: str | Path = ".",
    start_servers: bool = False,
) -> dict[str, Any]:
    path = Path(config_path or os.environ.get("BRAINDRAIN_CONFIG") or _DEFAULT_CONFIG)
    root = Path(project_root).expanduser().resolve()
    checks, tools = await asyncio.to_thread(_local_checks, path, root)
    if start_servers:
        checks += await check_servers(tools, root)
    counts = {status: sum(c.status == status for c in checks) for status in (OK, WARN, FAIL)}
    return {
        "ok": counts[FAIL] == 0,
        "counts": counts,
        "checks": [{k: v for k, v in asdict(c).items() if v} for c in checks],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnose a braindrain installation.")
    parser.add_argument("--path", default=".", help="project root to check (default: .)")
    parser.add_argument(
        "--start-servers",
        action="store_true",
        help="also start every configured MCP server; downloads packages on first use",
    )
    parser.add_argument("--json", action="store_true", help="print the raw report")
    args = parser.parse_args(argv)
    report = asyncio.run(run_doctor(project_root=args.path, start_servers=args.start_servers))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for check in report["checks"]:
            print(f"[{check['status']:<4}] {check['name']}: {check['detail']}")
            if check.get("fix"):
                print(f"       {check['fix']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
