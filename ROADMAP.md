# Roadmap

Last aligned with **v1.1.0** (2026-12-29).

Public planning for this repo. For **local-only** scratch notes, use **`.devdocs/`** (gitignored, never commit).

## Shipped in v1.1.0

- Security hardening for plan actions and telemetry, plus supported FastMCP and `mcp` versions.
- Codebase workflows that run against real MCP servers and report failed steps.
- `braindrain_doctor`, the optional tiered tool list, and the plan audit history app.
- Earlier merges now in a tagged release: MCP Apps dashboards, self-update, priming snapshots, config validation and CI.

## Shipped in v1.0.3

- Scriptlib (opt-in): harvest, search, describe, run, fork, record_result, refresh_index; integration in `braindrain/server.py` and workspace primer guidance.
- Subagent template deployment in `prime_workspace()` (Cursor + Codex templates, managed Codex config block).
- Token metrics checkpoint documentation (schema `1.0`) and installer/log path hygiene.

## Next (prioritized)

1. **L1 — Memory hardening**: retention and cleanup guidelines for `.braindrain/` and continual-learning index; document in this file and `README.md` when finalized.
2. **LLM wiki / context hub**: execute plans under `.cursor/plans/` (e.g. LLM wiki integration) with clear MCP surfaces and security boundaries.
3. **Admin / ops tools**: draft flows for operator-facing tools (see plan docs); keep `config/hub_config.yaml` and launcher paths in sync with `README.md` and `TODOS.md`.
4. **L2 / L3 memory tiers**: explicit semantics and optional `~/.braindrain/memory/` — design only until L1 is stable.

## Follow-ups from v1.1.0

- Decide what to do with PRs #183, #184 and #185 (OpenTelemetry spans, hybrid memory recall, model tiers). They were merged into each other's branches and never reached `main`, so they are not in v1.1.0.
- context-mode v2, FastMCP 4 and a Playwright entry: each needs its own evaluation.
- An HTTP MCP client, once a workflow needs a remote server. `github` is listed for discovery only until then.
- Remove `refresh_env_context` once primed projects no longer have rules that call it.

## Out of scope for this file

- Secrets, hostnames, tokens, or per-user MCP paths. Use `.env.example` and `README.md` for patterns, not live values.
