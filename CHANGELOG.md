# Changelog

All notable changes to this project are documented in this file.

The format is based on keeping a clear, user-facing history. Version in `VERSION` matches the release called out in `README.md`.

## Unreleased

## [1.1.0] — 2026-12-29

First tagged release. It covers everything merged since 1.0.3.

### Upgrade notes

- Restart the braindrain MCP connection after updating so the new tools and config load.
- These plan tools are gone: `audit_plan_implementation`, `apply_plan_todo_sync`, `mark_plan_merge_ready`, `archive_plan`, `enqueue_plan_continue`, `plan_board_handoff`. Use the buttons on `show_plan_board`.
- `refresh_env_context` still works but is deprecated. Use `get_env_context(refresh=True)`.
- `repo_mapper`, `filescope`, `sourcerer` and `text_editor` were removed from the default tool config. The first three pointed at programs braindrain doesn't install, and IDEs already cover the last. `github` is now listed for discovery only. A customized `hub_config.yaml` that refers to them needs updating.
- A workflow run now reports a tool error as a failed step. Check `status` and `failed_steps` in the result.

### Security

- Plan actions can no longer read or write plan files outside the project's plan folders.
- Branch, ref and PR values that start with `-` are rejected before they reach `git` or `gh`.
- Token checkpoints and telemetry redact secrets in more places, including non-string values and GitHub, GitLab, npm and Stripe keys.
- FastMCP moves to 3.4.17 and `mcp` to 1.30.0, which fix published advisories. Both now have upper bounds, so a new major version can't be installed by accident.
- The plan audit history export embeds its data safely when a plan name contains HTML.

### Fixed

- Ending a session with a very large summary no longer hangs the server.
- The plan auditor no longer reports finished meta plans as needing a split when their child plans are archived, and archiving a plan also removes it from the active list and `execution_order` in `_master.plan.md`.
- The plan auditor keeps the closing `---` of plan frontmatter on its own line.

### For users

- **`braindrain_doctor`**: checks launchers, config, Node, write access and Docker, and suggests a fix for each problem. Also available as `python -m braindrain.doctor`.
- **`show_plan_audit_history`**: charts how plans changed across past audits, inline in the chat.
- **Working codebase workflows**: `ingest_codebase`, `refactor_prep` and `refactor_prep_token_light` now run against real `repomix`, `jcodemunch`, `serena` and `ai_distiller` servers. They fall back to a local run when the Docker sandbox is unavailable.
- **Smaller tool list**: `modules.tool_gate.native_surface_mode: tiered` hides memory-admin tools, and scriptlib tools while scriptlib is off. The default is still `full`.
- **Inline dashboards**: token dashboard, plan board and SIGINT map as MCP Apps.
- **Self-update**: `check_hub_update` and `apply_hub_update` for installs cloned from git.
- **Safer priming**: `prime_workspace` snapshots project memory first, and `restore_prime_snapshot` rolls it back.
- **Plan tooling**: meta plans, a branch guard for plan builds, and plans stored outside the code repo. `daily_plan_audit.py` now accepts `--plans-root`, like the build guard and `/metaplan-closeout`.
- **Async runs**: `run_workflow` and `run_dream` can run in the background with `async_mode=true`; poll them with `get_task_status`.
- **Remote transport**: streamable HTTP replaces SSE.
- **`/brainlog`**: a Cursor command that saves what a chat achieved and decided.
- **CI badge**: GitHub Actions runs ruff + pytest on push and pull requests (see README Contributing section).
- **`braindrain-hub-pr` skill**: `prime_workspace` deploys bundle-listed Cursor skills from `config/templates/cursor-skills/` (included in `core` and `full` bundles). Documents hub-vs-consumer PR workflow in `docs/skill-braindrain-hub-pr.md`.
- **Scriptlib modularization**: scriptlib now treats project-local `.scriptlib/` and shared `~/.braindrain/scriptlib` as distinct layers, with promotion-only flow into the shared personal catalog.
- **New scriptlib MCP tools**: added promote, update discovery/application, maintenance, and catalog status flows for local/shared script operations.
- **Librarian-first routing**: freestanding reusable scripts are now expected to go through librarian decision flow (`reuse`, `fork`, or `new`) before a fresh script is created.
- **Model provenance controls**: added `provenance` config toggles for chat footer scope, plan metadata stamping, and subagent model tracing (`.braindrain/plan-reports/model-trace.jsonl`), plus audit report frontmatter fields for model/date/cursor mode attribution.
- **Cursor stop hook stability**: `on-stop-observe.sh` is now output-silent by default so Cursor stop-hook JSON parsing is not broken by plain-text stdout.

### For contributors

- `tests/test_version.py` fails when the version strings in the repo disagree.
- `StdioMCPClient` (`braindrain/mcp_stdio_client.py`) is the one stdio client for the workflow engine, the doctor and context-mode.
- **Config schema validation (P1a)**: `braindrain/config_schema.py` validates `config/hub_config.yaml` at startup with Pydantic v2 models (`modules`, `mcp_tools`, `workflows`, `models`, memory stack, `dreaming.weights`, `cost_tracking`, `provenance`, `planning_auditor`). Unknown top-level keys warn; `livingdash:` is excluded. Tests: `tests/test_config_schema.py`, `tests/test_dream_weights.py`.
- **Packaging unification (P0-2)**: `pyproject.toml` is the single canonical manifest with version floors; default install no longer pulls `sentence-transformers`/torch or unused `anthropic`. Optional extra: `pip install -e ".[embeddings]"`. `requirements.txt` is a compat shim (`-e .`). `install.sh` prefers `uv sync`, uses portable `sed`, and drops the Linux PyTorch CPU index hack. External deferred MCP commands in `hub_config.yaml` are version-pinned (see `config/hub_config.yaml` for the current pins).
- **CI foundation (P0-1)**: `.github/workflows/ci.yml` matrix (Python 3.11 / 3.12 / 3.14 × Ubuntu / macOS); `uv.lock` for reproducible installs; ruff lint+format in `pyproject.toml`; `.pre-commit-config.yaml` (ruff, trailing whitespace, EOF fixer, gitleaks). Use `uv sync --group dev` locally. `pytest` marker `local_only` skips machine-dependent tests in CI.
- **`deploy_cursor_skill_templates`**: `braindrain/workspace_primer.py` copies `config/templates/cursor-skills/<id>/SKILL.md` → `.cursor/skills/<id>/SKILL.md` per bundle `skills:` list. Tests in `tests/test_workspace_primer_hooks.py`.
- **Subagent templates**: single source tree `config/templates/agents/` deploys to `.cursor/agents/` and/or `.codex/agents/` depending on the resolved IDE set; duplicate `cursor-subagents/` and `codex-subagents/` template dirs were removed. Skills remain under `config/templates/cursor-skills/`. Added `daily-plan-auditor` agent and planning close-out guidance in Ruler `RULES.md`. Planning audit script moves `archived` plans into `<ide>/plans/.plan.archives/`. Tests: `tests/test_plan_auditor_master.py`.
- Added provenance-aware runtime/tooling paths in `braindrain/server.py`, `braindrain/config.py`, `braindrain/types.py`, and `scripts/daily_plan_audit.py`, with tests in `tests/test_plan_auditor_master.py` and `tests/test_provenance_config.py`.

## [1.0.3] — 2026-04-10

### For users

- You can opt into **scriptlib**: harvest and search reusable scripts, run them through MCP, and keep guidance in agent rules when scriptlib is enabled for a workspace.
- **prime_workspace** deploys Cursor/Codex subagent markdown into `.cursor/agents/` and `.codex/agents/` with optional `sync_subagents` and `codex_agent_targets`. (Older docs referred to split template trees; the repo now uses a single canonical tree — see 1.1.0.)
- **Token checkpoint protocol** and optional `.braindrain/token-metrics.jsonl` schema `1.0` are documented in templates and README for consistent observability.

### For contributors

- Added librarian Cursor agent stub and `scriptlib-librarian` skill; `network_connectivity_check.py` for workspace connectivity checks.
- Tests: `tests/test_scriptlib.py` (scriptlib unit coverage).
- Merge branch combines token-stats rule updates, scriptlib stack, and learning-layer subagent deployment (resolved `workspace_primer.py` to keep both scriptlib seeding and subagent flows).
