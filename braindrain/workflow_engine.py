"""Workflow engine (Phase 3).

Executes configured workflows by calling downstream MCP tools step-by-step.
Intermediate step outputs are kept out of chat context by routing large blobs
through context-mode (FTS5) and returning handles/previews instead.

Execution includes a Docker-backed sandbox stage (llm-sandbox) for processing
and summarizing step outputs into a token/size budget without leaking the full
intermediate payload back to the caller.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from braindrain.config import Config
from braindrain.mcp_stdio_client import StdioMCPClient, StdioMCPSession
from braindrain.output_router import should_route
from braindrain.repo_stats import count_repo_files
from braindrain.serena_project import ensure_serena_project, find_project_root
from braindrain.telemetry import TelemetrySession
from braindrain.types import MCPToolConfig

try:
    from llm_sandbox import ArtifactSandboxSession

    LLM_SANDBOX_AVAILABLE = True
except Exception:  # pragma: no cover
    ArtifactSandboxSession = None
    LLM_SANDBOX_AVAILABLE = False

logger = logging.getLogger(__name__)

_ROUTED_PREVIEW_CHARS = 400
_INLINE_PREVIEW_CHARS = 5000
_ERROR_CHARS = 1000

_HEAVY_TOOLS = frozenset({"jcodemunch"})
_HEAVY_TOOLS_BUDGET_OPTION = "heavy_tools_when_token_budget_gte"
_LEGACY_HEAVY_TOOLS_BUDGET_OPTION = "include_repo_mapper_when_token_budget_gte"


class WorkflowStepError(RuntimeError):
    """A step cannot run or did not succeed."""


class StepSkipped(RuntimeError):
    """A step does not apply to this run."""


@dataclass(frozen=True)
class WorkflowStep:
    """One configured step.

    - ``args``: fixed arguments.
    - ``arg_map``: tool argument -> workflow argument.
    - ``args_from``: tool argument -> ``<step id>.<field>`` of an earlier step's output.
    - ``requires``: workflow arguments without which the step is skipped.
    """

    name: str
    id: str
    args: dict[str, Any] = field(default_factory=dict)
    arg_map: dict[str, str] = field(default_factory=dict)
    args_from: dict[str, str] = field(default_factory=dict)
    requires: tuple[str, ...] = ()

    @property
    def tool(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def method(self) -> str:
        return self.name.split(".", 1)[-1]

    @classmethod
    def parse(cls, raw: Any) -> WorkflowStep:
        data = raw if isinstance(raw, dict) else {"name": str(raw)}
        name = str(data.get("name") or "")
        if not name:
            raise ValueError(f"Workflow step has no name: {raw!r}")
        return cls(
            name=name,
            id=str(data.get("id") or name.split(".", 1)[-1]),
            args=dict(data.get("args") or {}),
            arg_map=dict(data.get("arg_map") or {}),
            args_from=dict(data.get("args_from") or {}),
            requires=tuple(data.get("requires") or ()),
        )

    def describe(self) -> str:
        inputs = [f"{k}={json.dumps(v)}" for k, v in self.args.items()]
        inputs += [f"{k}=<{source}>" for k, source in self.arg_map.items()]
        inputs += [f"{k}=<result {ref}>" for k, ref in self.args_from.items()]
        text = f"`{self.name}`"
        if inputs:
            text += f" ({', '.join(inputs)})"
        if self.requires:
            text += f" - only when {', '.join(self.requires)} is given"
        return text


@dataclass(frozen=True)
class StepResult:
    step: str
    ok: bool
    started_at: str
    finished_at: str
    output: Any
    routed: bool
    route_handle: str | None = None
    route_preview: str | None = None
    route_suggested_queries: list[str] | None = None
    error: str | None = None
    skipped: bool = False
    warning: str | None = None


def _estimate_tokens(text: str) -> int:
    # same heuristic used elsewhere (directional only)
    return max(0, len(text) // 4)


def _safe_json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _result_text(output: Any) -> str:
    """Text a tool returned, without the MCP envelope when there is one."""
    if isinstance(output, dict) and isinstance(output.get("content"), list):
        texts = [
            str(item.get("text", ""))
            for item in output["content"]
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        if texts:
            return "\n".join(texts)
    return _safe_json_dumps(output)


def _result_data(output: Any) -> Any:
    """Structured data a tool returned, decoding JSON sent as text."""
    data = output.get("structuredContent") if isinstance(output, dict) else None
    if isinstance(data, dict) and set(data) == {"result"}:
        data = data["result"]
    if data is None:
        data = _result_text(output)
    if isinstance(data, str):
        try:
            return json.loads(data)
        except json.JSONDecodeError:
            return data
    return data


def _lookup_step_output(reference: str, results: Mapping[str, StepResult]) -> Any:
    step_id, _, path = str(reference).partition(".")
    result = results.get(step_id)
    if result is None or not path:
        raise WorkflowStepError(f"'{reference}' does not name a field of an earlier step")
    if result.skipped:
        raise StepSkipped(f"skipped: depends on skipped step '{step_id}'")
    if not result.ok:
        raise WorkflowStepError(f"not run: step '{step_id}' failed")
    value = _result_data(result.output)
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise WorkflowStepError(f"step '{step_id}' returned no '{path}'")
        value = value[part]
    return value


# The next two functions also run inside the Docker sandbox (see `_summarize_in_sandbox`),
# so they may only depend on `json`.
def _summary_object_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    steps = payload.get("steps") or []
    summary_steps: list[dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        entry = {
            "step": step.get("step"),
            "ok": step.get("ok"),
            "routed": step.get("routed"),
            "handle": step.get("route_handle"),
            "preview": step.get("route_preview"),
            "suggested_queries": step.get("route_suggested_queries"),
            "error": step.get("error"),
        }
        if step.get("skipped"):
            entry["skipped"] = True
        if step.get("warning"):
            entry["warning"] = step.get("warning")
        summary_steps.append(entry)
    return {
        "workflow": payload.get("workflow"),
        "generated_at": payload.get("generated_at"),
        "steps": summary_steps,
    }


def _bounded_summary_json(payload: dict[str, Any], max_chars: int) -> str:
    obj = _summary_object_from_payload(payload)

    def dump() -> str:
        return json.dumps(obj, ensure_ascii=False)

    out = dump()
    if len(out) <= max_chars:
        return out

    for limit in (2000, 1000, 500, 200):
        for step in obj["steps"]:
            preview = step.get("preview")
            if isinstance(preview, str) and len(preview) > limit:
                step["preview"] = preview[:limit] + "\n…(truncated)…"
            if isinstance(step.get("suggested_queries"), list):
                step["suggested_queries"] = step["suggested_queries"][:3]
        out = dump()
        if len(out) <= max_chars:
            return out

    for step in obj["steps"]:
        step.pop("preview", None)
    out = dump()
    if len(out) <= max_chars:
        return out

    # Stay valid JSON even when the budget is too small for the details.
    obj["steps"] = [{"step": step["step"], "ok": step["ok"]} for step in obj["steps"]]
    obj["truncated"] = True
    return dump()


def _summarize_in_sandbox(*, payload: dict[str, Any], max_chars: int = 8000) -> dict[str, Any]:
    """
    Use llm-sandbox (Docker) to produce a size-bounded summary.

    This intentionally does NOT call an LLM; it just runs deterministic Python
    code in an isolated container so later phases can swap in true PTC/LLM
    summarization without changing the workflow engine API surface.
    """
    raw = _safe_json_dumps(payload)

    def result(mode: str, summary: str) -> dict[str, Any]:
        return {
            "mode": mode,
            "bytes_in": len(raw.encode("utf-8", errors="ignore")),
            "bytes_out": len(summary.encode("utf-8", errors="ignore")),
            "summary": summary,
        }

    def local(mode: str) -> dict[str, Any]:
        # Deterministic local summary (still size bounded)
        return result(mode, _bounded_summary_json(payload, max_chars=max_chars))

    if not LLM_SANDBOX_AVAILABLE:
        return local("local_fallback")

    if os.environ.get("BRAINDRAIN_DISABLE_DOCKER_SANDBOX") in {"1", "true", "TRUE", "yes", "YES"}:
        return local("local_fallback_disabled_docker")

    # If Docker isn't available, don't hang: fallback quickly.
    try:
        import docker  # type: ignore

        docker.from_env(timeout=2).ping()
    except Exception:
        return local("local_fallback_no_docker")

    code = "\n\n".join(
        [
            "from __future__ import annotations\nimport json",
            inspect.getsource(_summary_object_from_payload),
            inspect.getsource(_bounded_summary_json),
            f"print(_bounded_summary_json(json.loads({json.dumps(raw)}), {int(max_chars)}))",
        ]
    )

    # Keep runtime configs tight; no user-provided overrides here.
    # network_mode: none ensures the sandbox has no internet access.
    runtime_configs = {"network_mode": "none"}
    try:
        with ArtifactSandboxSession(backend="docker", runtime_configs=runtime_configs) as session:
            out = (session.run(code).output or "").strip()
        json.loads(out)
    except Exception as e:
        # e.g. the image cannot be pulled; the step results must not be lost with it.
        logger.warning("Workflow sandbox failed, summarizing locally: %s", e)
        return local("local_fallback_sandbox_error")
    return result("llm_sandbox_docker", out)


def _int_option(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def should_run_workflow_step(
    *, step: Any, workflow, args: dict[str, Any]
) -> tuple[bool, str | None]:
    """
    Gate optional workflow steps (distiller for large repos, heavy index when budget is low).
    """
    options = getattr(workflow, "options", None) or {}
    parsed = step if isinstance(step, WorkflowStep) else WorkflowStep.parse(step)
    path = str(args.get("path") or ".")

    absent = [name for name in parsed.requires if args.get(name) in (None, "")]
    if absent:
        return False, f"skipped: needs workflow argument(s) {', '.join(absent)}"

    distiller_threshold = options.get("distiller_when_file_count_gt")
    if parsed.tool == "ai_distiller" and distiller_threshold is not None:
        threshold = _int_option(distiller_threshold)
        file_count = count_repo_files(path)
        if file_count <= threshold:
            return False, f"skipped: file_count={file_count} <= distiller_threshold={threshold}"

    budget_gte = options.get(
        _HEAVY_TOOLS_BUDGET_OPTION, options.get(_LEGACY_HEAVY_TOOLS_BUDGET_OPTION)
    )
    if parsed.tool in _HEAVY_TOOLS and budget_gte is not None:
        gate = _int_option(budget_gte)
        budget = _int_option(args.get("token_budget", getattr(workflow, "token_budget", 0)))
        if budget < gate:
            return False, f"skipped: token_budget={budget} < {_HEAVY_TOOLS_BUDGET_OPTION}={gate}"

    return True, None


def _normalize_workflow_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve ``path`` and make ``file`` relative to the project root.

    Servers run with ``path`` as their working directory, so a relative path would
    otherwise be resolved twice.
    """
    normalized = dict(args)
    path = Path(str(args.get("path") or ".")).expanduser().resolve()
    if not path.is_dir():
        raise WorkflowStepError(f"path is not a directory: {path}")
    normalized["path"] = str(path)

    if file_arg := args.get("file"):
        root = find_project_root(path)
        candidates = [(base / str(file_arg)).resolve() for base in (path, root)]
        found = next((c for c in candidates if c.is_file() and c.is_relative_to(root)), None)
        if found is None:
            raise WorkflowStepError(f"file not found inside {root}: {file_arg}")
        normalized["file"] = found.relative_to(root).as_posix()
    return normalized


class _SessionPool:
    """Keeps one live server per tool for the duration of a workflow run.

    Some servers hold results in memory or temp files that vanish when they exit.
    """

    def __init__(self, cwd: str) -> None:
        self._cwd = cwd
        self._sessions: dict[str, StdioMCPSession] = {}

    async def get(self, tool: MCPToolConfig) -> StdioMCPSession:
        session = self._sessions.get(tool.name)
        if session is not None and not session.usable:
            await self._sessions.pop(tool.name).close()
            session = None
        if session is None:
            session = StdioMCPClient(
                tool.command,
                env=tool.env,
                cwd=self._cwd,
                startup_timeout_s=tool.startup_timeout_s,
                call_timeout_s=tool.call_timeout_s,
            ).new_session()
            try:
                await session.open()
            except BaseException:
                await session.close()
                raise
            self._sessions[tool.name] = session
        return session

    async def close(self) -> None:
        while self._sessions:
            _, session = self._sessions.popitem()
            await session.close()


class WorkflowEngine:
    def __init__(
        self, *, config: Config, telemetry: TelemetrySession, context_mode_client_getter
    ) -> None:
        self._config = config
        self._telemetry = telemetry
        self._get_context_mode_client = context_mode_client_getter

    async def _maybe_route(
        self, *, tool_name: str, step: str, output_obj: Any, intent: str
    ) -> tuple[bool, dict[str, Any]]:
        """
        Route large outputs through context-mode, returning a small envelope.
        """
        text = _result_text(output_obj)
        if not should_route(text, min_chars=5000):
            return False, {"output": output_obj}

        client = self._get_context_mode_client()
        if client is None:
            # can't route; return preview only
            return True, {
                "route_preview": text[:_ROUTED_PREVIEW_CHARS],
                "warning": "context_mode not configured; full output was not indexed",
            }

        # Reuse existing markdown routing format used elsewhere (keep consistent)
        md = f"""# Workflow step output

- workflow: `{intent}`
- tool: `{tool_name}`
- step: `{step}`

```
{text}
```
"""
        try:
            index_result = await client.index_markdown(
                content_md=md, source=f"workflow:{intent}", intent=intent
            )
            failure = _result_text(index_result) if index_result.get("isError") else None
        except Exception as e:
            failure = str(e)
        if failure:
            return True, {
                "route_preview": text[:_ROUTED_PREVIEW_CHARS],
                "warning": f"full output was not indexed: {failure[:_ERROR_CHARS]}",
            }

        handle = f"{intent}:{tool_name}:{step}:{datetime.now().strftime('%Y%m%d%H%M%S')}"
        suggested_queries = [
            f"{intent} {tool_name} {step}",
            f"{tool_name} {step} error",
            f"{tool_name} {step} result",
        ]
        return True, {
            "route_handle": handle,
            "route_preview": text[:_ROUTED_PREVIEW_CHARS],
            "route_suggested_queries": suggested_queries,
            "context_mode": {"indexed_via": "ctx_index", "index_result": index_result},
        }

    async def _call_step(
        self,
        *,
        step: WorkflowStep,
        args: dict[str, Any],
        results: Mapping[str, StepResult],
        pool: _SessionPool,
    ) -> dict[str, Any]:
        """Run one step's tool, raising unless it really succeeded."""
        tool = self._config.get_tool(step.tool)
        if tool is None:
            raise WorkflowStepError(f"Tool '{step.tool}' not configured")
        if not tool.command:
            raise WorkflowStepError(
                f"Tool '{step.tool}' is discovery-only; workflows need a stdio command"
            )

        explicit = dict(step.args)
        for target, source in step.arg_map.items():
            if args.get(source) not in (None, ""):
                explicit[target] = args[source]
        for target, reference in step.args_from.items():
            explicit[target] = _lookup_step_output(reference, results)

        config_warning = None
        if step.tool == "serena":
            config_warning = ensure_serena_project(find_project_root(Path(args["path"])))

        session = await pool.get(tool)
        output = await session.call_tool(step.method, explicit, context_args=args)
        if output.get("isError"):
            raise WorkflowStepError(_result_text(output)[:_ERROR_CHARS] or "tool reported an error")
        if config_warning and _result_data(output) in ([], {}, ""):
            raise WorkflowStepError(f"No symbols found, probably because {config_warning}")
        return output

    async def _run_step(
        self,
        *,
        step: WorkflowStep,
        workflow,
        args: dict[str, Any],
        results: Mapping[str, StepResult],
        pool: _SessionPool,
    ) -> StepResult:
        started = datetime.now().isoformat()

        def finish(*, ok: bool, output: Any = None, routed: bool = False, **extra) -> StepResult:
            return StepResult(
                step=step.name,
                ok=ok,
                started_at=started,
                finished_at=datetime.now().isoformat(),
                output=output,
                routed=routed,
                **extra,
            )

        try:
            run_step, skip_reason = should_run_workflow_step(
                step=step, workflow=workflow, args=args
            )
            if not run_step:
                raise StepSkipped(skip_reason)
            output = await self._call_step(step=step, args=args, results=results, pool=pool)
        except StepSkipped as e:
            return finish(ok=True, skipped=True, route_preview=str(e))
        except Exception as e:
            return finish(ok=False, error=str(e) or type(e).__name__)

        routed, envelope = await self._maybe_route(
            tool_name=step.tool, step=step.name, output_obj=output, intent=workflow.name
        )
        if not routed:
            preview = _result_text(output)[:_INLINE_PREVIEW_CHARS]
            return finish(ok=True, output=output, route_preview=preview)
        return finish(
            ok=True,
            output=output,
            routed=True,
            route_handle=envelope.get("route_handle"),
            route_preview=envelope.get("route_preview"),
            route_suggested_queries=envelope.get("route_suggested_queries"),
            warning=envelope.get("warning"),
        )

    async def run(self, *, name: str, args: dict[str, Any]) -> dict[str, Any]:
        wf = self._config.get_workflow(name)
        if not wf:
            return {
                "error": f"Workflow '{name}' not found",
                "available": [w.name for w in self._config.workflows],
            }

        steps_out: list[StepResult] = []

        requested_role = str(args.get("role", "")).strip()
        if wf.required_roles and requested_role and requested_role not in wf.required_roles:
            return {
                "workflow": name,
                "status": "role_not_allowed",
                "required_roles": wf.required_roles,
                "provided_role": requested_role,
            }

        missing = [a for a in wf.options.get("required_args") or [] if args.get(a) in (None, "")]
        if missing:
            return {
                "workflow": name,
                "status": "missing_arguments",
                "missing": missing,
                "input_examples": wf.input_examples,
            }
        try:
            run_args = _normalize_workflow_args(args)
        except WorkflowStepError as e:
            return {"workflow": name, "status": "invalid_arguments", "error": str(e)}

        # Execute steps sequentially (simple, deterministic)
        results: dict[str, StepResult] = {}
        pool = _SessionPool(cwd=run_args["path"])
        try:
            for raw_step in wf.steps:
                step = WorkflowStep.parse(raw_step)
                result = await self._run_step(
                    step=step, workflow=wf, args=run_args, results=results, pool=pool
                )
                steps_out.append(result)
                results[step.id] = result
        finally:
            await pool.close()

        failed_steps = [s.step for s in steps_out if not s.ok]

        raw_payload = {
            "workflow": name,
            "generated_at": datetime.now().isoformat(),
            "args": args,
            "steps": [json.loads(_safe_json_dumps(s.__dict__)) for s in steps_out],
        }

        sandbox_summary = _summarize_in_sandbox(
            payload=raw_payload, max_chars=min(8000, wf.token_budget * 4)
        )

        # Telemetry attribution: raw vs returned (estimated)
        raw_text = _safe_json_dumps(raw_payload)
        actual_text = _safe_json_dumps(sandbox_summary)
        self._telemetry.record(
            tool_name="run_workflow",
            raw_text=raw_text,
            actual_text=actual_text,
            module="workflow_engine",
            meta={"workflow": name, "steps": wf.steps, "sandbox_mode": sandbox_summary.get("mode")},
        )

        try:
            summary = json.loads(sandbox_summary["summary"])
        except (KeyError, TypeError, json.JSONDecodeError):
            summary = sandbox_summary

        return {
            "workflow": name,
            "status": "failed" if failed_steps else "completed",
            "failed_steps": failed_steps,
            "token_budget": wf.token_budget,
            "sandbox": {
                "enabled": True,
                "mode": sandbox_summary.get("mode"),
                "bytes_in": sandbox_summary.get("bytes_in"),
            },
            "result": summary,
        }

    def plan(self, *, name: str, args: dict[str, Any]) -> dict[str, Any]:
        wf = self._config.get_workflow(name)
        if not wf:
            return {
                "error": f"Workflow '{name}' not found",
                "available": [w.name for w in self._config.workflows],
            }

        md = f"""# Workflow plan: `{name}`

## Inputs

```json
{json.dumps(args or {}, indent=2, ensure_ascii=False)}
```

## Steps
{chr(10).join(f"- {WorkflowStep.parse(s).describe()}" for s in wf.steps)}

## Output routing
- Large step outputs will be routed through **context-mode** (FTS5) and returned as handles + previews.

## Token budget
- `token_budget`: **{wf.token_budget}** (used as a size cap for the final summary payload)

## Safety
- Docker sandbox is used for intermediate processing/summarization (network: none).
"""
        return {
            "workflow": name,
            "token_budget": wf.token_budget,
            "plan_markdown": md,
            "plan_before_run": wf.plan_before_run,
        }
