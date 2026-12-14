"""Agent plugins: custom Python agents from installed packages (``relay.agents`` entry points).

Only the entry points named in ``RELAY_AGENT_PLUGINS`` (comma-separated) are loaded, so installing
a package never runs its code by itself. A plugin that fails to load, returns something other
than ``AgentPlugin`` values or reuses an ``agent_id`` is skipped and logged, like a bad manifest:
one broken plugin never stops the gateway. The types plugins use are in ``relay_runtime``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable, Iterable
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from relay_runtime import (
    AGENT_PLUGIN_GROUP,
    AgentPlugin,
    AgentPluginContext,
    AgentRuntime,
    RegistryToolExecutor,
    ToolRegistry,
    TraceManager,
)
from relay_runtime.ports.tools import ToolExecutor

logger = logging.getLogger(__name__)

EntryPointLookup = Callable[[str], Iterable[EntryPoint]]


class _NoPluginTools(ToolExecutor):
    """Executor for a plugin agent that registered no tools."""

    async def execute(self, session_id, *, tool_name, arguments, idempotency_key=None):
        del session_id, arguments, idempotency_key
        return {"error": f"unknown_tool:{tool_name}"}


def plugin_names_from_env() -> list[str]:
    """``RELAY_AGENT_PLUGINS``: entry point names, comma-separated; empty means none."""
    raw = os.environ.get("RELAY_AGENT_PLUGINS", "")
    return [name.strip() for name in raw.split(",") if name.strip()]


def _default_lookup(group: str) -> Iterable[EntryPoint]:
    return entry_points(group=group)


def build_plugin_runtime(plugin: AgentPlugin, *, model_router: Any, timeout_seconds: float) -> AgentRuntime:
    registry = plugin.tool_registry or ToolRegistry()
    return AgentRuntime(
        model_router=model_router,
        agent=plugin.agent,
        speech_keyterms=tuple(plugin.speech_keyterms),
        tool_executor=RegistryToolExecutor(
            registry=registry,
            delegate=plugin.tool_executor or _NoPluginTools(),
            trace_manager=TraceManager(),
            default_timeout_seconds=timeout_seconds,
        ),
    )


def load_agent_plugins(
    names: list[str],
    *,
    context: AgentPluginContext,
    runtimes: dict[str, AgentRuntime],
    closers: list[Callable[[], Awaitable[None]]],
    lookup: EntryPointLookup = _default_lookup,
    timeout_seconds: float = 30.0,
) -> list[str]:
    """Register the agents of each named plugin; returns the agent ids loaded."""
    if not names:
        return []
    available = {ep.name: ep for ep in lookup(AGENT_PLUGIN_GROUP)}
    loaded: list[str] = []
    for name in names:
        entry_point = available.get(name)
        if entry_point is None:
            logger.error("agent plugin skipped: %s: no %s entry point with that name is installed", name, AGENT_PLUGIN_GROUP)
            continue
        try:
            register = entry_point.load()
            provided = list(register(context) or [])
        except Exception as exc:  # a broken plugin must not stop the gateway
            logger.error("agent plugin skipped: %s: %s: %s", name, type(exc).__name__, exc)
            continue
        for plugin in provided:
            if not isinstance(plugin, AgentPlugin):
                logger.error("agent plugin skipped: %s: returned %s, expected AgentPlugin", name, type(plugin).__name__)
                continue
            if not plugin.agent_id or plugin.agent_id in runtimes:
                logger.error("agent plugin skipped: %s: agent_id %r is empty or already registered", name, plugin.agent_id)
                continue
            runtimes[plugin.agent_id] = build_plugin_runtime(
                plugin, model_router=context.model_router, timeout_seconds=timeout_seconds
            )
            if plugin.aclose is not None:
                closers.append(plugin.aclose)
            loaded.append(plugin.agent_id)
            logger.info("agent %s loaded from plugin %s", plugin.agent_id, name)
    return loaded
