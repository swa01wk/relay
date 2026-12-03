"""The tool-result convention (``relay_runtime.tool_results``): the keys every tool result can rely on, what the model
reads of a result, and the once-per-tool warning when a tool breaks the convention. Scripted model, no real API."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import pytest

from relay_runtime import ModelRouter, RegistryToolExecutor, ToolClassification, ToolDefinition, ToolRegistry, ToolUsingAgent
from relay_runtime.ports.model import ModelProvider
from relay_runtime.ports.tools import ToolExecutor
from relay_runtime.tool_results import convention_issue, shape_for_model


def test_the_convention_keys_come_first_whatever_order_the_tool_used():
    result = {"rows": [1, 2, 3], "message": "Saved", "fields": {"amount": "too high"}, "error": "invalid", "headline": "Fact"}
    assert list(json.loads(shape_for_model(result, limit=10_000))) == ["headline", "error", "fields", "message", "rows"]


def test_text_is_not_escaped_and_other_values_are_untouched():
    text = shape_for_model({"payout": "₹3,16,803", "n": 3}, limit=1000)
    assert "₹3,16,803" in text and "\\u" not in text
    assert json.loads(text) == {"payout": "₹3,16,803", "n": 3}


def test_a_result_that_is_not_an_object_is_wrapped_for_the_model():
    assert json.loads(shape_for_model([1, 2], limit=100)) == {"result": [1, 2]}


def test_a_long_result_keeps_the_headline_and_says_it_was_cut():
    result = {"rows": ["x" * 50] * 400, "headline": "The one fact that matters"}
    text = shape_for_model(result, limit=500)
    assert text.startswith('{"headline": "The one fact that matters"')
    assert "[result cut:" in text and "more characters" in text
    assert shape_for_model({"a": 1}, limit=500) == '{"a": 1}'  # short results are unchanged, no marker


@pytest.mark.parametrize("result, issue", [
    ({"orders": []}, None),
    ({"headline": "Fact", "orders": []}, None),
    ({"error": "not_found"}, None),
    ({"error": "invalid", "fields": {"amount": "too high"}}, None),
    ({"message": "Saved", "order": {}}, None),
    (["a", "b"], "the result is not a JSON object"),
    ({"headline": ""}, "headline must be a non-empty string"),
    ({"headline": 5}, "headline must be a non-empty string"),
    ({"error": {"code": 1}}, "error must be a string"),
    ({"error": "invalid", "fields": ["amount"]}, "fields must be an object"),
    ({"message": 3}, "message must be a string"),
])
def test_convention_issue_names_the_problem_and_never_the_value(result, issue):
    assert convention_issue(result) == issue


class Capture(ModelProvider):
    """Calls one tool, then answers; keeps what the model was given for the tool result."""

    def __init__(self) -> None:
        self.tool_text: str | None = None
        self.round = 0

    async def stream_completion(self, session_id, *, messages, tools=None) -> AsyncIterator[dict[str, Any]]:
        del session_id, tools
        self.round += 1
        if self.round == 1:
            yield {"type": "tool_calls", "calls": [{"id": "c1", "name": "list_things", "arguments": "{}"}]}
        else:
            self.tool_text = next(m["content"] for m in messages if m["role"] == "tool")
            yield {"type": "token", "text": "ok"}

    async def cancel(self, session_id: str) -> None:
        del session_id


@pytest.mark.asyncio
async def test_the_model_reads_the_headline_first_even_when_the_result_is_far_over_the_limit():
    reg = ToolRegistry()
    reg.register(ToolDefinition(name="list_things", classification=ToolClassification.READ_ONLY, description="Things",
                                input_schema={"type": "object", "properties": {}}))
    model = Capture()
    agent = ToolUsingAgent(ModelRouter(model), system_prompt="x", registry=reg)

    async def run_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"things": [{"id": i, "note": "n" * 40} for i in range(500)], "headline": "500 things, the oldest is thing 0"}

    async def request_action(name: str, params: dict[str, Any], **kwargs: Any) -> None:
        return None

    context = {"messages": [], "user_text": "list", "session_id": "s", "turn_id": "t", "run_tool": run_tool, "request_action": request_action}
    assert "".join([t async for t in agent.stream_model_turn("s", context)]) == "ok"
    assert model.tool_text is not None
    assert model.tool_text.startswith('{"headline": "500 things, the oldest is thing 0"')
    assert "[result cut:" in model.tool_text


class Delegate(ToolExecutor):
    def __init__(self, result: Any) -> None:
        self.result = result

    async def execute(self, session_id, *, tool_name, arguments, idempotency_key=None):
        return self.result


@pytest.mark.asyncio
async def test_a_tool_that_breaks_the_convention_is_warned_about_once_without_its_values(caplog):
    reg = ToolRegistry()
    reg.register(ToolDefinition(name="get_x", classification=ToolClassification.READ_ONLY, description="X",
                                input_schema={"type": "object", "properties": {}}))
    executor = RegistryToolExecutor(registry=reg, delegate=Delegate({"error": {"code": "SECRET-123"}}))
    with caplog.at_level(logging.WARNING, logger="relay_runtime.registry_tool_executor"):
        for _ in range(3):
            await executor.execute("s", tool_name="get_x", arguments={})
    warnings = [r.getMessage() for r in caplog.records if "convention" in r.getMessage()]
    assert warnings == ["tool result breaks the convention tool=get_x issue=error must be a string"]
    assert "SECRET-123" not in caplog.text
