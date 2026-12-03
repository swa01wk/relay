"""The inspector and `relay logs` show what the user said in each turn, for typed and for spoken turns."""

from __future__ import annotations

from relay_protocol import EventType, RelayEvent, RelayEventMetadata
from relay_runtime.session_timeline import build_session_timeline


def ev(seq: int, kind: EventType, payload: dict | None = None, turn: str | None = None) -> RelayEvent:
    return RelayEvent(type=kind, metadata=RelayEventMetadata(session_id="s", sequence=seq, source="test", turn_id=turn), payload=payload or {})


def user_texts(events: list[RelayEvent]) -> list[str | None]:
    return [t["user_text"] for t in build_session_timeline(events)["turns"]]


def test_a_typed_message_is_shown_as_before():
    events = [
        ev(1, EventType.TURN_STARTED, turn="t1"),
        ev(2, EventType.TRANSCRIPT_FINAL, {"text": "what is my balance"}, turn="t1"),
        ev(3, EventType.RESPONSE_COMPLETED, {"text": "₹2,68,356"}, turn="t1"),
    ]
    assert user_texts(events) == ["what is my balance"]


def test_a_spoken_message_published_before_its_turn_joins_that_turn():
    """Voice: the final transcript has no turn_id because the turn starts only when the utterance is committed."""
    events = [
        ev(1, EventType.TRANSCRIPT_FINAL, {"text": "block my"}),
        ev(2, EventType.TRANSCRIPT_FINAL, {"text": "debit card"}),
        ev(3, EventType.TURN_STARTED, turn="t1"),
        ev(4, EventType.RESPONSE_COMPLETED, {"text": "I have prepared the block."}, turn="t1"),
        ev(5, EventType.TURN_COMPLETED, turn="t1"),
        ev(6, EventType.TRANSCRIPT_FINAL, {"text": "and my pin"}),  # heard while the answer was still being given
        ev(7, EventType.TURN_STARTED, turn="t2"),
        ev(8, EventType.RESPONSE_COMPLETED, {"text": "Never share it."}, turn="t2"),
    ]
    turns = build_session_timeline(events)["turns"]
    assert [t["user_text"] for t in turns] == ["block my debit card", "and my pin"]
    assert [t["assistant_text"] for t in turns] == ["I have prepared the block.", "Never share it."]


def test_words_with_no_turn_after_them_and_turns_with_no_words_are_left_alone():
    events = [
        ev(1, EventType.TURN_STARTED, turn="t1"),
        ev(2, EventType.RESPONSE_COMPLETED, {"text": "Hello"}, turn="t1"),
        ev(3, EventType.TRANSCRIPT_FINAL, {"text": "trailing words"}),
    ]
    assert user_texts(events) == [None]
