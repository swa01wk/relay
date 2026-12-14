"""Agent plugins: custom Python agents that live in their own package, outside this repository.

A plugin is an installed Python package that publishes an entry point in the ``relay.agents``
group. The entry point is a callable that takes an :class:`AgentPluginContext` and returns the
agents it provides as :class:`AgentPlugin` values (an empty list when it has nothing to serve,
for example because its own configuration is missing)::

    # pyproject.toml of the plugin package
    [project.entry-points."relay.agents"]
    my-agents = "my_package.relay_plugin:register"

    # my_package/relay_plugin.py
    def register(context: AgentPluginContext) -> list[AgentPlugin]:
        return [AgentPlugin(agent_id="my-agent", agent=MyAgent(context.model_router))]

The gateway loads only the entry points named in ``RELAY_AGENT_PLUGINS``; installing a package
is not enough to run its code. Like ``agents/*.yaml`` manifests, plugin agents serve dev sessions
(``RELAY_DEV_SESSIONS=1``): sessions started with a project key never use them.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from relay_runtime.model_router import ModelRouter
from relay_runtime.ports.agent import AgentAdapter
from relay_runtime.ports.tools import ToolExecutor
from relay_runtime.tool_registry import ToolRegistry

AGENT_PLUGIN_GROUP = "relay.agents"


@dataclass(frozen=True)
class AgentPluginContext:
    """What the gateway hands a plugin when it loads it."""

    model_router: ModelRouter
    # The end user the business's server named when it started a session (``{"id", "attributes"}``),
    # or ``None``. Read it on each turn: sessions are created after plugins load.
    end_user_for_session: Callable[[str], dict[str, Any] | None]


@dataclass
class AgentPlugin:
    """One agent a plugin provides."""

    agent_id: str
    agent: AgentAdapter
    # Tools the agent may call through Relay's executor (approvals, timeouts, tracing). Leave both
    # unset for an agent that calls no Relay tools.
    tool_registry: ToolRegistry | None = None
    tool_executor: ToolExecutor | None = None
    # Words voice recognition should listen for in this agent's sessions.
    speech_keyterms: tuple[str, ...] = ()
    # Called once when the gateway shuts down (close HTTP clients and the like).
    aclose: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)
