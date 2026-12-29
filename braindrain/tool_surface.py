"""Which native tools the server lists (``modules.tool_gate.native_surface_mode``)."""

from __future__ import annotations

from collections.abc import Iterable

FULL = "full"
TIERED = "tiered"

# Stays listed so scriptlib can still be turned on.
_SCRIPTLIB_SWITCH = "scriptlib_enable"

MEMORY_ADMIN_TOOLS = frozenset(
    {
        "evaluate_lesson_candidate_tool",
        "evaluate_memory_candidate",
        "get_dream_status",
        "get_event_stats",
        "get_memory_metrics",
        "get_provider_context_policy",
        "record_memory_metric",
        "record_observer_event",
        "review_playbook",
        "run_dream",
    }
)


def hidden_tools(mode: str, tool_names: Iterable[str], *, scriptlib_enabled: bool) -> set[str]:
    """Tools to hide. MCP App tools are never hidden: their iframes need them listed."""
    if mode != TIERED:
        return set()
    hidden = set()
    for name in tool_names:
        if name.startswith(("show_", "poll_")):
            continue
        unused_scriptlib = (
            name.startswith("scriptlib_") and name != _SCRIPTLIB_SWITCH and not scriptlib_enabled
        )
        if unused_scriptlib or name in MEMORY_ADMIN_TOOLS:
            hidden.add(name)
    return hidden
