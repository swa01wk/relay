"""A session can be started with its own speech-recognition language (``speech_language``)."""

from starlette.testclient import TestClient

from relay_gateway.app import create_app
from relay_gateway.core.container import session_manager


def test_dev_session_keeps_its_speech_language():
    with TestClient(create_app()) as client:
        created = client.post(
            "/dev/sessions", json={"project_id": "p", "agent_id": "a", "speech_language": "ar-SA"}
        )
        assert created.status_code == 200
        assert session_manager.speech_language_for(created.json()["session_id"]) == "ar-SA"
        plain = client.post("/dev/sessions", json={"project_id": "p", "agent_id": "a"}).json()
        assert session_manager.speech_language_for(plain["session_id"]) is None


def test_bad_speech_language_is_refused():
    with TestClient(create_app()) as client:
        for bad in ("arabic please", "AR", "ar-SA; rm", "x" * 20):
            response = client.post(
                "/dev/sessions", json={"project_id": "p", "agent_id": "a", "speech_language": bad}
            )
            assert response.status_code == 422, bad


def test_stt_is_built_with_the_session_language(monkeypatch):
    from relay_adapter_realtime_pipecat import stt_selection

    seen: dict = {}

    def fake_build(*, keyterms=(), language=None):
        seen["language"] = language
        return None

    monkeypatch.setattr("relay_adapter_speech_deepgram.build_pipecat_stt_service", fake_build)
    monkeypatch.delenv("RELAY_STT_PROVIDER", raising=False)
    stt_selection.build_stt_service(keyterms=(), language="ar")
    assert seen["language"] == "ar"
