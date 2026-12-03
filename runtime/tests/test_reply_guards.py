"""Reply guards in the agent loop: a turn that did things but wrote nothing gets one reply, and a reply that
tells the user to approve a change that was never proposed gets one correction. Scripted model, no real API."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from relay_runtime import ModelRouter, ToolClassification, ToolDefinition, ToolRegistry, ToolUsingAgent
from relay_runtime.hitl_manager import ACTION_APPROVED_PREFIX, ACTION_REJECTED_PREFIX, HITLManager
from relay_runtime.ports.model import ModelProvider

Step = Callable[[list[dict[str, Any]], Any], list[dict[str, Any]]]


class ScriptedModel(ModelProvider):
    """Each call to the model consumes the next scripted step: a list of stream chunks."""

    def __init__(self, steps: list[list[dict[str, Any]]]) -> None:
        self.steps = list(steps)
        self.seen: list[dict[str, Any]] = []  # per call: tool names offered and the system messages

    async def stream_completion(self, session_id, *, messages, tools=None) -> AsyncIterator[dict[str, Any]]:
        del session_id
        self.seen.append({
            "tools": [t["function"]["name"] for t in tools or []],
            "system": [m["content"] for m in messages if m["role"] == "system"],
            "last_role": messages[-1]["role"],
        })
        for chunk in self.steps.pop(0) if self.steps else [{"type": "token", "text": "(script ended)"}]:
            yield chunk

    async def cancel(self, session_id: str) -> None:
        del session_id


def say(text: str) -> list[dict[str, Any]]:
    return [{"type": "token", "text": text}]


def call(name: str, **arguments: Any) -> list[dict[str, Any]]:
    return [{"type": "tool_calls", "calls": [{"id": f"c-{name}", "name": name, "arguments": json.dumps(arguments)}]}]


def registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ToolDefinition(
        name="get_balance", classification=ToolClassification.READ_ONLY, description="Balance",
        input_schema={"type": "object", "properties": {}},
    ))
    reg.register(ToolDefinition(
        name="close_account", classification=ToolClassification.SIDE_EFFECTING, description="Close an account",
        input_schema={"type": "object", "required": ["account_id"], "properties": {"account_id": {"type": "string"}}},
    ))
    return reg


async def run_turn(model: ScriptedModel, *, user_text: str = "hi", pending: bool = False) -> tuple[str, list[dict[str, Any]]]:
    reg = registry()
    agent = ToolUsingAgent(ModelRouter(model), system_prompt="Bank", registry=reg)
    approvals: list[dict[str, Any]] = []

    async def run_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"balance": 100}

    async def request_approval(tool_name: str, arguments: dict[str, Any], **kwargs: Any) -> None:
        approvals.append({"tool": tool_name, "arguments": arguments, **kwargs})

    async def request_action(name: str, params: dict[str, Any], **kwargs: Any) -> None:
        return None

    async def request_action_result(name: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        return "applied", {}

    context = {
        "messages": [], "user_text": user_text, "session_id": "s", "turn_id": "t", "run_tool": run_tool,
        "request_hitl_approval": request_approval, "request_action": request_action,
        "request_action_result": request_action_result, "has_pending_approval": lambda: pending,
    }
    text = "".join([t async for t in agent.stream_model_turn("s", context)])
    return text, approvals


@pytest.mark.asyncio
async def test_a_turn_that_ran_tools_but_wrote_nothing_gets_one_reply_without_tools():
    model = ScriptedModel([call("get_balance"), [], say("Your balance is ₹100.")])
    text, _ = await run_turn(model, user_text="what is my balance")
    assert text == "Your balance is ₹100."
    assert len(model.seen) == 3
    assert "You have not written a reply" in model.seen[2]["system"][-1]
    assert model.seen[2]["tools"] == []  # a reply is wanted, not more calls


@pytest.mark.asyncio
async def test_a_proposal_with_no_text_gets_a_reply_telling_the_user_what_waits():
    model = ScriptedModel([call("close_account", account_id="CA-1", summary="Close CA-1"), [], say("I've asked you to approve closing CA-1.")])
    text, approvals = await run_turn(model, user_text="close my current account")
    assert [a["tool"] for a in approvals] == ["close_account"]
    assert text == "I've asked you to approve closing CA-1."


@pytest.mark.asyncio
async def test_the_reply_guard_also_applies_when_the_round_limit_is_used_up():
    agent_steps = [call("get_balance") for _ in range(4)] + [say("Done: balance is ₹100.")]
    model = ScriptedModel(agent_steps)
    text, _ = await run_turn(model)
    assert text == "Done: balance is ₹100."
    assert model.seen[-1]["tools"] == []


@pytest.mark.asyncio
async def test_asking_to_approve_with_nothing_proposed_is_corrected_by_proposing_it():
    model = ScriptedModel([
        say("I've prepared the closure. Please approve it in the assistant panel."),
        call("close_account", account_id="CA-1", summary="Close CA-1"),
        say("Now it is waiting for your approval."),
    ])
    text, approvals = await run_turn(model, user_text="close my current account")
    assert [a["tool"] for a in approvals] == ["close_account"]  # the claim is now true
    assert text.startswith("I've prepared the closure.") and "\n\n" in text and text.endswith("waiting for your approval.")
    assert "no approval request exists" in model.seen[1]["system"][-1]
    assert "close_account" in model.seen[1]["tools"]


@pytest.mark.asyncio
async def test_the_correction_may_instead_withdraw_the_claim():
    model = ScriptedModel([say("Approve it in the assistant panel."), say("Nothing has been proposed yet; shall I?")])
    text, approvals = await run_turn(model)
    assert not approvals and text.endswith("Nothing has been proposed yet; shall I?")


@pytest.mark.asyncio
async def test_the_correction_runs_once_per_turn():
    model = ScriptedModel([say("Please approve it in the assistant panel."), say("Please approve it in the assistant panel.")])
    text, _ = await run_turn(model)
    assert len(model.seen) == 2 and text.count("assistant panel") == 2


@pytest.mark.asyncio
async def test_no_correction_when_the_approval_really_was_proposed_this_turn():
    model = ScriptedModel([call("close_account", account_id="CA-1", summary="Close CA-1"), say("Please approve it in the assistant panel.")])
    text, approvals = await run_turn(model)
    assert len(approvals) == 1 and len(model.seen) == 2 and text == "Please approve it in the assistant panel."


@pytest.mark.asyncio
async def test_no_correction_while_an_earlier_approval_is_still_pending():
    model = ScriptedModel([say("Yes — please approve it in the assistant panel.")])
    text, _ = await run_turn(model, user_text="did you do it?", pending=True)
    assert len(model.seen) == 1 and text.startswith("Yes")


@pytest.mark.asyncio
async def test_no_correction_after_the_user_decided():
    model = ScriptedModel([say("You approved it, so the approval request is done.")])
    text, _ = await run_turn(model, user_text=f"{ACTION_APPROVED_PREFIX} close_account saved")
    assert len(model.seen) == 1 and text.startswith("You approved")


@pytest.mark.asyncio
async def test_ordinary_replies_cost_no_extra_model_call():
    model = ScriptedModel([call("get_balance"), say("Your balance is ₹100.")])
    text, _ = await run_turn(model)
    assert len(model.seen) == 2 and text == "Your balance is ₹100."


@pytest.mark.asyncio
async def test_the_turn_after_a_rejection_cannot_propose_the_change_again():
    model = ScriptedModel([call("close_account", account_id="CA-1", summary="Close CA-1"), say("Understood, nothing was changed.")])
    text, approvals = await run_turn(model, user_text=f"{ACTION_REJECTED_PREFIX} Close CA-1")
    assert model.seen[0]["tools"] == []  # the turn only acknowledges the decline: no lookups, no change tools
    assert "declined the change" in model.seen[0]["system"][-1]
    assert not approvals  # the call is refused, not turned into a new approval request
    assert text == "Understood, nothing was changed."


@pytest.mark.asyncio
async def test_asking_to_approve_right_after_a_rejection_is_corrected_without_tools():
    model = ScriptedModel([say("I've put it on screen. Approve it there if you want me to go ahead."), say("Understood, nothing was changed.")])
    text, approvals = await run_turn(model, user_text=f"{ACTION_REJECTED_PREFIX} Close CA-1")
    assert not approvals
    assert text.endswith("\n\nUnderstood, nothing was changed.")
    assert "declined the change" in model.seen[1]["system"][-1] and model.seen[1]["tools"] == []


@pytest.mark.asyncio
async def test_a_correction_starts_a_clean_paragraph_even_if_the_model_opens_with_blank_space():
    model = ScriptedModel([
        say("Please approve it in the assistant panel."),
        [{"type": "token", "text": "\n"}, {"type": "token", "text": "\n"}, {"type": "token", "text": "Nothing has been proposed."}],
    ])
    text, _ = await run_turn(model)
    assert text == "Please approve it in the assistant panel.\n\nNothing has been proposed."


def test_hitl_manager_reports_pending_approvals():
    manager = HITLManager()
    assert not manager.has_pending()
    record = manager.register_request(tool_name="close_account", arguments={"account_id": "CA-1"})
    assert manager.has_pending()
    manager.reject(record.approval_id)
    assert not manager.has_pending()
