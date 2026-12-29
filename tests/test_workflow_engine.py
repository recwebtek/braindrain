import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from braindrain.config import Config
from braindrain.mcp_stdio_client import MCPProtocolError, StdioMCPClient, expand_env
from braindrain.serena_project import ensure_serena_project
from braindrain.task_manager import TaskManager
from braindrain.telemetry import telemetry_from_config
from braindrain.types import WorkflowConfig
from braindrain.workflow_engine import (
    WorkflowEngine,
    WorkflowStep,
    _bounded_summary_json,
    should_run_workflow_step,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FAKE_CMD = f"{sys.executable} {REPO_ROOT / 'tests' / 'fake_mcp_tool_server.py'}"


def _external_steps(config: Config) -> list[tuple[str, WorkflowStep]]:
    return [
        (wf.name, step)
        for wf in config.workflows
        for step in map(WorkflowStep.parse, wf.steps)
        if step.tool != "braindrain"
    ]


def _make_test_config(tmp_path: Path, workflows: list[dict] | None = None) -> Config:
    """The shipped config with every stdio command pointed at the fake server."""
    raw = yaml.safe_load((REPO_ROOT / "config/hub_config.yaml").read_text(encoding="utf-8"))
    for tool in raw["mcp_tools"]:
        if tool.get("command"):
            tool["command"] = FAKE_CMD
    raw["workflows"] += workflows or []
    cfg_path = tmp_path / "hub_config.yaml"
    cfg_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return Config(cfg_path)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "pkg").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "pkg" / "mod.py").write_text("class Widget: ...\n", encoding="utf-8")
    return root


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BRAINDRAIN_DISABLE_DOCKER_SANDBOX", "1")

    def _run(name: str, args: dict, workflows: list[dict] | None = None) -> dict:
        engine = WorkflowEngine(
            config=_make_test_config(tmp_path, workflows),
            telemetry=telemetry_from_config({"log_file": str(tmp_path / "telemetry.jsonl")}),
            # No context-mode: routing falls back to preview + warning
            context_mode_client_getter=lambda: None,
        )
        return asyncio.run(engine.run(name=name, args=args))

    return _run


def _steps(result: dict) -> dict[str, dict]:
    return {step["step"]: step for step in result["result"]["steps"]}


def test_workflow_catalog_present(tmp_path):
    catalog = _make_test_config(tmp_path).get_workflow_catalog()
    names = {w["name"] for w in catalog["workflows"]}
    assert {"ingest_codebase", "refactor_prep", "refactor_prep_token_light"} <= names


def test_ingest_runs_against_real_tool_names_and_routes(run, project):
    result = run("ingest_codebase", {"path": str(project)})
    assert result["status"] == "completed", result
    steps = _steps(result)
    assert steps["ai_distiller.distill_directory"]["skipped"] is True
    # Reading the pack only works while the server that made it is still running.
    read = steps["repomix.read_repomix_output"]
    assert read["routed"] is True
    assert "compress=True" in read["preview"]
    assert "not indexed" in read["warning"]
    index = json.loads(steps["jcodemunch.index_folder"]["preview"])
    assert index["path"] == index["cwd"] == str(project.resolve())
    assert index["use_ai_summaries"] is False
    assert index["surface"] == "full"


def test_refactor_prep_maps_arguments_and_earlier_output(run, project):
    result = run(
        "refactor_prep", {"path": str(project / "pkg"), "symbol": "Widget", "file": "mod.py"}
    )
    assert result["status"] == "completed", result
    steps = _steps(result)
    references = json.loads(steps["serena.find_referencing_symbols"]["preview"])
    assert references == {"name_path": "Widget", "relative_path": "pkg/mod.py"}
    assert json.loads(steps["jcodemunch.get_blast_radius"]["preview"])["repo"] == "fake/repo"
    config = yaml.safe_load((project / ".serena/project.yml").read_text(encoding="utf-8"))
    assert config["language_servers"] == ["python"]


def test_references_are_skipped_without_a_file(run, project):
    steps = _steps(run("refactor_prep", {"path": str(project), "symbol": "Widget"}))
    assert steps["serena.find_referencing_symbols"]["skipped"] is True


def test_tool_error_is_a_failed_step(run, project):
    result = run("refactor_prep", {"path": str(project), "symbol": "Missing"})
    assert result["status"] == "failed"
    assert result["failed_steps"] == ["jcodemunch.get_blast_radius"]
    assert "Symbol not found" in _steps(result)["jcodemunch.get_blast_radius"]["error"]


def test_failures_are_reported_and_do_not_stop_later_steps(run, project):
    steps = [
        "jcodemunch.fail_tool",
        {"name": "jcodemunch.get_blast_radius", "args_from": {"repo": "fail_tool.repo"}},
        {"name": "jcodemunch.index_folder", "args": {"nope": 1}},
        "github.create_pull_request",
        "jcodemunch.exit_server",
        {"name": "jcodemunch.index_folder", "id": "after_exit"},
        "serena.find_referencing_symbols",
        "ai_distiller.index_folder",
    ]
    result = run("broken", {"path": str(project)}, [{"name": "broken", "steps": steps}])
    errors = [step["error"] for step in result["result"]["steps"]]
    assert "deliberate failure" in errors[0]
    assert "step 'fail_tool' failed" in errors[1]
    assert "does not accept argument(s): nope" in errors[2]
    assert "discovery-only" in errors[3]
    assert "exited while running 'exit_server'" in errors[4]
    assert errors[5] is None, "a crashed server should be restarted for the next step"
    assert "missing required argument(s): name_path, relative_path" in errors[6]
    assert errors[7] is None


@pytest.mark.parametrize(
    ("args", "status"),
    [
        ({}, "missing_arguments"),
        ({"symbol": "X", "path": "/no/such/dir"}, "invalid_arguments"),
        ({"symbol": "X", "file": "../outside.py"}, "invalid_arguments"),
    ],
)
def test_bad_workflow_arguments_are_rejected_before_starting_servers(run, project, args, status):
    (project.parent / "outside.py").write_text("", encoding="utf-8")
    assert run("refactor_prep", {"path": str(project), **args})["status"] == status


@pytest.mark.parametrize(
    "option", ["heavy_tools_when_token_budget_gte", "include_repo_mapper_when_token_budget_gte"]
)
def test_heavy_tool_budget_option_and_legacy_alias(option):
    wf = WorkflowConfig(name="w", description="", steps=[], options={option: 2000})
    step = {"name": "jcodemunch.index_folder"}
    assert should_run_workflow_step(step=step, workflow=wf, args={"token_budget": 1999})[0] is False
    assert should_run_workflow_step(step=step, workflow=wf, args={"token_budget": 2000})[0] is True


def test_sandbox_failure_keeps_step_results(run, project, monkeypatch):
    class BrokenSandbox:
        def __init__(self, **_kwargs):
            raise RuntimeError("cannot pull image")

    class FakeDocker:
        @staticmethod
        def from_env(timeout):
            return type("Client", (), {"ping": lambda self: True})()

    monkeypatch.setitem(sys.modules, "docker", FakeDocker)
    monkeypatch.setattr("braindrain.workflow_engine.LLM_SANDBOX_AVAILABLE", True)
    monkeypatch.setattr("braindrain.workflow_engine.ArtifactSandboxSession", BrokenSandbox)
    monkeypatch.delenv("BRAINDRAIN_DISABLE_DOCKER_SANDBOX")
    result = run("refactor_prep", {"path": str(project), "symbol": "Widget"})
    assert result["sandbox"]["mode"] == "local_fallback_sandbox_error"
    assert len(result["result"]["steps"]) == 4


def test_sandbox_program_matches_local_summary(run, project, monkeypatch):
    """The program sent to Docker must run on its own and give the same summary."""

    class LocalSandbox:
        def __init__(self, **_kwargs): ...
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def run(self, code):
            done = subprocess.run(
                [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
            )
            return type("Result", (), {"output": done.stdout})()

    class FakeDocker:
        @staticmethod
        def from_env(timeout):
            return type("Client", (), {"ping": lambda self: True})()

    args = {"path": str(project), "symbol": "Widget"}
    local = run("refactor_prep", args)["result"]["steps"]
    monkeypatch.setitem(sys.modules, "docker", FakeDocker)
    monkeypatch.setattr("braindrain.workflow_engine.LLM_SANDBOX_AVAILABLE", True)
    monkeypatch.setattr("braindrain.workflow_engine.ArtifactSandboxSession", LocalSandbox)
    monkeypatch.delenv("BRAINDRAIN_DISABLE_DOCKER_SANDBOX")
    result = run("refactor_prep", args)
    assert result["sandbox"]["mode"] == "llm_sandbox_docker"
    assert result["result"]["steps"] == local


@pytest.mark.parametrize("max_chars", [50, 700, 3000])
def test_bounded_summary_is_always_valid_json(max_chars):
    steps = [{"step": f"s{i}", "ok": True, "route_preview": "é" * 4000} for i in range(4)]
    summary = json.loads(_bounded_summary_json({"workflow": "w", "steps": steps}, max_chars))
    assert [s["step"] for s in summary["steps"]] == ["s0", "s1", "s2", "s3"]


def test_plan_describes_inputs(tmp_path):
    engine = WorkflowEngine(
        config=_make_test_config(tmp_path), telemetry=None, context_mode_client_getter=lambda: None
    )
    markdown = engine.plan(name="refactor_prep", args={"symbol": "X"})["plan_markdown"]
    assert "`jcodemunch.get_blast_radius` (symbol=<symbol>, repo=<result index.repo>)" in markdown
    assert "only when file is given" in markdown


def test_startup_failure_and_timeouts_are_clear():
    crash = StdioMCPClient(f"{sys.executable} -c \"import sys; sys.exit('boom')\"")
    with pytest.raises(MCPProtocolError, match="failed to start.*boom"):
        asyncio.run(crash.list_tools())
    hang = StdioMCPClient(
        f'{sys.executable} -c "import time; time.sleep(60)"', startup_timeout_s=0.5
    )
    with pytest.raises(MCPProtocolError, match="did not start within 0.5s"):
        asyncio.run(hang.list_tools())


def test_slow_tool_call_times_out():
    async def _call():
        async with StdioMCPClient(FAKE_CMD, call_timeout_s=0.2).session() as session:
            with pytest.raises(MCPProtocolError, match="did not finish within 0.2s"):
                await session.call_tool("sleep_tool")
            assert not session.usable

    asyncio.run(_call())


def test_expand_env(monkeypatch):
    monkeypatch.setenv("BD_SET", "value")
    monkeypatch.delenv("BD_UNSET", raising=False)
    env = {"A": "x-${BD_SET}", "B": "${BD_UNSET:-fallback}", "C": "${BD_UNSET}", "D": "plain"}
    assert expand_env(env) == {"A": "x-value", "B": "fallback", "D": "plain"}


def test_serena_config_ignores_gitignored_files_and_is_never_overwritten(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("vendor/\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "vendor").mkdir()
    for i in range(10):
        (tmp_path / "vendor" / f"{i}.ts").write_text("", encoding="utf-8")
    assert ensure_serena_project(tmp_path) is None
    config_path = tmp_path / ".serena" / "project.yml"
    assert yaml.safe_load(config_path.read_text())["language_servers"] == ["python"]

    config_path.write_text("language_servers: [typescript]\n", encoding="utf-8")
    assert "mainly python" in ensure_serena_project(tmp_path)
    assert config_path.read_text() == "language_servers: [typescript]\n"
    config_path.write_text("language_servers: [python_pyrefly]\n", encoding="utf-8")
    assert ensure_serena_project(tmp_path) is None


@pytest.mark.local_only
def test_pinned_servers_expose_every_bound_tool():
    """Starts the real pinned servers (downloads them on first use)."""
    config = Config(REPO_ROOT / "config/hub_config.yaml")
    problems: list[str] = []
    exposed = {}
    for tool in config.mcp_tools:
        if tool.command:
            client = StdioMCPClient(tool.command, env=tool.env, cwd=REPO_ROOT)
            exposed[tool.name] = asyncio.run(client.list_tools())
            assert exposed[tool.name], tool.name

    for workflow, step in _external_steps(config):
        spec = exposed[step.tool].get(step.method)
        if spec is None:
            problems.append(f"{workflow}: {step.name} does not exist")
            continue
        bound = {**step.args, **step.arg_map, **step.args_from}
        accepted = spec.input_schema.get("properties", {})
        problems += [f"{workflow}: {step.name} has no '{k}'" for k in bound if k not in accepted]
        required = set(spec.input_schema.get("required", [])) - {"path"}  # always supplied
        problems += [f"{workflow}: {step.name} needs '{k}'" for k in required - bound.keys()]
    assert not problems


def test_task_manager_tracks_completion() -> None:
    manager = TaskManager()

    async def _run() -> None:
        record = await manager.submit(
            task_type="unit", runner=lambda: asyncio.sleep(0, result={"ok": True})
        )
        assert record.status in {"queued", "running"}
        await asyncio.sleep(0.01)
        state = await manager.as_dict(record.task_id)
        assert state["status"] == "completed"
        assert state["result"] == {"ok": True}

    asyncio.run(_run())
