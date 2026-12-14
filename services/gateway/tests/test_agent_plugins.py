"""Agent plugins: custom agents loaded from installed packages named in RELAY_AGENT_PLUGINS."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

import pytest

from relay_gateway.services.agent_plugin_service import load_agent_plugins, plugin_names_from_env
from relay_protocol import EventType
from relay_runtime import (
    AGENT_PLUGIN_GROUP,
    AgentPlugin,
    AgentPluginContext,
    AgentRuntime,
    MemoryEventStore,
    ModelRouter,
    PersistingEventGateway,
    SessionManager,
)
from relay_runtime.ports.agent import AgentAdapter
from relay_runtime.ports.model import ModelProvider


class _NoModel(ModelProvider):
    async def stream_completion(self, session_id: str, *, messages: list[dict[str, Any]], tools: Any = None) -> AsyncIterator[dict[str, Any]]:
        del session_id, messages, tools
        yield {"type": "token", "text": "default reply"}

    async def cancel(self, session_id: str) -> None:
        del session_id


class EchoAgent(AgentAdapter):
    """Replies with the user's text and the session's end user, without a model."""

    def __init__(self, context: AgentPluginContext) -> None:
        self.context = context

    async def on_turn(self, session_id: str, *, context: dict[str, Any]) -> list[Any]:
        return []

    async def stream_turn(self, session_id: str, *, context: dict[str, Any]) -> AsyncIterator[str]:
        user = self.context.end_user_for_session(session_id) or {}
        yield f"echo {context['user_text']} for {user.get('id', 'nobody')}"


class _EntryPoint:
    def __init__(self, name: str, target: Any) -> None:
        self.name = name
        self._target = target

    def load(self) -> Any:
        if isinstance(self._target, Exception):
            raise self._target
        return self._target


def _lookup(*entry_points: _EntryPoint):
    def lookup(group: str):
        assert group == AGENT_PLUGIN_GROUP
        return list(entry_points)

    return lookup


def _context(users: dict[str, dict[str, Any]] | None = None) -> AgentPluginContext:
    users = {} if users is None else users
    return AgentPluginContext(model_router=ModelRouter(_NoModel()), end_user_for_session=lambda sid: users.get(sid))


def _echo_plugin(context: AgentPluginContext) -> list[AgentPlugin]:
    return [AgentPlugin(agent_id="echo", agent=EchoAgent(context), speech_keyterms=("Mall of Arabia",))]


def test_plugin_names_from_env(monkeypatch):
    monkeypatch.setenv("RELAY_AGENT_PLUGINS", " sia-bridge, ,other ")
    assert plugin_names_from_env() == ["sia-bridge", "other"]
    monkeypatch.delenv("RELAY_AGENT_PLUGINS")
    assert plugin_names_from_env() == []


def test_named_plugin_registers_its_agents():
    runtimes: dict[str, AgentRuntime] = {}
    closers: list[Any] = []
    loaded = load_agent_plugins(
        ["echo-plugin"], context=_context(), runtimes=runtimes, closers=closers, lookup=_lookup(_EntryPoint("echo-plugin", _echo_plugin))
    )
    assert loaded == ["echo"]
    assert isinstance(runtimes["echo"].agent, EchoAgent)
    assert runtimes["echo"].speech_keyterms == ("Mall of Arabia",)
    assert closers == []


def test_installed_but_unnamed_plugins_never_load():
    called: list[str] = []

    def register(context: AgentPluginContext) -> list[AgentPlugin]:
        called.append("yes")
        return _echo_plugin(context)

    runtimes: dict[str, AgentRuntime] = {}
    assert load_agent_plugins([], context=_context(), runtimes=runtimes, closers=[], lookup=_lookup(_EntryPoint("echo-plugin", register))) == []
    assert load_agent_plugins(["other"], context=_context(), runtimes=runtimes, closers=[], lookup=_lookup(_EntryPoint("echo-plugin", register))) == []
    assert called == [] and runtimes == {}


def test_broken_plugins_are_skipped_and_logged(caplog):
    def raises(context: AgentPluginContext) -> list[AgentPlugin]:
        raise RuntimeError("missing SIA_BRIDGE_TOKEN")

    def wrong_type(context: AgentPluginContext) -> list[Any]:
        return ["not a plugin"]

    runtimes: dict[str, AgentRuntime] = {"taken": object()}  # type: ignore[dict-item]

    def duplicate(context: AgentPluginContext) -> list[AgentPlugin]:
        return [AgentPlugin(agent_id="taken", agent=EchoAgent(context))]

    caplog.set_level(logging.ERROR)
    loaded = load_agent_plugins(
        ["import-fails", "raises", "wrong-type", "duplicate", "echo-plugin"],
        context=_context(),
        runtimes=runtimes,
        closers=[],
        lookup=_lookup(
            _EntryPoint("import-fails", ImportError("no module named sia")),
            _EntryPoint("raises", raises),
            _EntryPoint("wrong-type", wrong_type),
            _EntryPoint("duplicate", duplicate),
            _EntryPoint("echo-plugin", _echo_plugin),
        ),
    )
    assert loaded == ["echo"]
    messages = "\n".join(r.getMessage() for r in caplog.records)
    for name in ("import-fails", "raises", "wrong-type", "duplicate"):
        assert f"agent plugin skipped: {name}" in messages


def test_plugin_with_nothing_to_serve_registers_nothing():
    runtimes: dict[str, AgentRuntime] = {}
    loaded = load_agent_plugins(["quiet"], context=_context(), runtimes=runtimes, closers=[], lookup=_lookup(_EntryPoint("quiet", lambda c: [])))
    assert loaded == [] and runtimes == {}


def test_plugin_shutdown_hook_is_collected():
    async def aclose() -> None:
        return None

    closers: list[Any] = []

    def register(context: AgentPluginContext) -> list[AgentPlugin]:
        return [AgentPlugin(agent_id="echo", agent=EchoAgent(context), aclose=aclose)]

    load_agent_plugins(["p"], context=_context(), runtimes={}, closers=closers, lookup=_lookup(_EntryPoint("p", register)))
    assert closers == [aclose]


@pytest.mark.asyncio
async def test_session_runs_on_plugin_agent_and_sees_its_end_user():
    users: dict[str, dict[str, Any]] = {}
    runtimes: dict[str, AgentRuntime] = {}
    context = _context(users)
    load_agent_plugins(["echo-plugin"], context=context, runtimes=runtimes, closers=[], lookup=_lookup(_EntryPoint("echo-plugin", _echo_plugin)))

    store = MemoryEventStore()
    manager = SessionManager(
        event_gateway=PersistingEventGateway(store),
        agent_runtime=AgentRuntime(model_router=context.model_router, agent=EchoAgent(context)),
        agent_runtimes=runtimes,
        session_lock=None,
        idle_grace_seconds=0,
    )
    session, _ = await manager.create_dev_session(project_id="p", agent_id="echo", end_user={"id": "link-123"})
    users[session.session_id] = {"id": "link-123"}
    try:
        await manager.submit_user_text(session.session_id, "hello")
    finally:
        await manager.end_session(session.session_id)

    completed = [e for e in store.all_events() if e.type == EventType.RESPONSE_COMPLETED]
    assert completed[-1].payload["text"] == "echo hello for link-123"
