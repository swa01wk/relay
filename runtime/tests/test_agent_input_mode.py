"""A custom agent learns whether a turn was typed or spoken (``context["input_mode"]``)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from relay_runtime import AgentRuntime, MemoryEventStore, ModelRouter, PersistingEventGateway, SessionManager
from relay_runtime.ports.agent import AgentAdapter
from relay_runtime.turn_manager import TurnManager


class RecordingAgent(AgentAdapter):
    def __init__(self) -> None:
        self.modes: list[str] = []

    async def on_turn(self, session_id: str, *, context: dict[str, Any]) -> list[Any]:
        return []

    async def stream_turn(self, session_id: str, *, context: dict[str, Any]) -> AsyncIterator[str]:
        self.modes.append(context["input_mode"])
        yield "ok"


@pytest.mark.asyncio
async def test_typed_turn_is_text():
    agent = RecordingAgent()
    runtime = AgentRuntime(model_router=ModelRouter(None), agent=agent)  # type: ignore[arg-type]
    manager = SessionManager(event_gateway=PersistingEventGateway(MemoryEventStore()), agent_runtime=runtime)
    session, _ = await manager.create_dev_session(project_id="p", agent_id="a")
    try:
        await manager.submit_user_text(session.session_id, "hello")
    finally:
        await manager.end_session(session.session_id)
    assert agent.modes == ["text"]


@pytest.mark.asyncio
async def test_spoken_turn_is_voice():
    runtime = MagicMock()
    runtime.run_streaming_turn = AsyncMock(return_value="Okay.")
    manager = SessionManager(event_gateway=PersistingEventGateway(MemoryEventStore()), agent_runtime=runtime)
    session, _ = await manager.create_dev_session(project_id="p", agent_id="a")
    session.turn_manager = TurnManager()
    session.turn_manager.on_user_speech_started()
    try:
        await manager.notify_voice_transcript_final(session.session_id, "my email is sara at example dot com")
        for _ in range(50):
            if runtime.run_streaming_turn.await_count:
                break
            await asyncio.sleep(0.02)
    finally:
        await manager.end_session(session.session_id)
    assert runtime.run_streaming_turn.await_args.kwargs["input_mode"] == "voice"
