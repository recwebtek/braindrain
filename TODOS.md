# TODOs (release-aligned)

Synced with **v1.1.0** cut. Move items to **Done** when merged; keep bullets concrete.

**Local-only** drafts belong under **`.devdocs/`** (gitignored). This file is what we ship for public tracking.

## Done (v1.1.0)

- [x] Security fixes and dependency caps
- [x] Working codebase workflows and an updated tool catalog
- [x] `braindrain_doctor` and `native_surface_mode`
- [x] Plan audit history MCP App
- [x] CI for the test suite, lint and formatting
- [x] Plan auditor `--plans-root` and archive fixes
- [x] Close duplicate and superseded bot PRs

## Done (v1.0.3)

- [x] Scriptlib core + MCP tools + `tests/test_scriptlib.py`
- [x] Subagent templates + `prime_workspace` `sync_subagents` / `codex_agent_targets`
- [x] Resolve `workspace_primer.py` merge: keep scriptlib seeding + subagent deployment + Codex managed block
- [x] Document token checkpoint protocol and metrics schema in templates and README

## Open

- [ ] Track the test files that `tests/` ignore rules still keep local, so CI runs them
- [ ] Decide how to redact secrets in the local memory stores without stripping file paths from them
- [ ] Review the four remaining speedup PRs: #199, #167, #149, #123
- [ ] Decide what to do with the LivingDash branch, #44
- [ ] Rebase or drop the work from #183, #184 and #185, which never reached `main`
- [ ] Define L1 retention policy for `.braindrain/` and continual-learning index (document in README + this file)
- [ ] Implement LLM wiki / admin-ops flows per `.cursor/plans/*` and link implementation PRs here
- [ ] Verify `gh`/SSH remote for `recwebtek/braindrain` in all contributor environments (document host alias if required)

## Done (historical)

_Use this section for older releases if needed._
