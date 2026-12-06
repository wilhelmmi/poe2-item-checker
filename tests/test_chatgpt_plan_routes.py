from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app.api import chatgpt_plan
from app.core.config import get_settings
from app.evaluation.service import get_evaluation_provider
from app.main import app

ORIGIN = "http://127.0.0.1:8080"
PREFIX = "/api/chatgpt-plan"


@pytest.fixture
def local_plan(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("POE2_AI_PROVIDER", "chatgpt_plan")
    monkeypatch.setenv("POE2_BIND_ADDRESS", "127.0.0.1")
    monkeypatch.setenv("CHATGPT_PLAN_STATE_FILE", str(tmp_path / "session.json"))
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-live-key")
    get_settings.cache_clear()
    get_evaluation_provider.cache_clear()
    fake = Mock()
    fake.connected.return_value = False
    fake.begin.return_value = "https://auth.openai.com/oauth/authorize?state=synthetic"
    fake.complete = AsyncMock(side_effect=lambda *_: setattr(fake.connected, "return_value", True))
    fake.disconnect = AsyncMock(return_value=True)
    fake.access_token = AsyncMock(return_value="test-access")
    monkeypatch.setattr(chatgpt_plan, "get_chatgpt_plan_session", lambda: fake)
    yield fake
    get_evaluation_provider.cache_clear()
    get_settings.cache_clear()


def test_browser_connect_status_and_disconnect(local_plan):
    client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    status = client.get(PREFIX + "/status")
    assert status.json() == {"mode": "chatgpt_plan", "connected": False}
    assert status.headers["referrer-policy"] == "no-referrer"
    assert client.get("/docs").headers["referrer-policy"] == "same-origin"
    start = client.post(PREFIX + "/start", headers={"Origin": ORIGIN})
    assert start.status_code == 303
    assert start.headers["location"].startswith("https://auth.openai.com/")
    assert start.headers["cache-control"] == "no-store"
    assert start.headers["referrer-policy"] == "no-referrer"
    reply = client.get(PREFIX + "/callback", params={
        "state": "synthetic", "code": "example-code", "client_id": "oaiapp_mock",
    })
    local_plan.complete.assert_awaited_once_with("synthetic", "example-code", "oaiapp_mock")
    assert reply.headers["location"] == "/?chatgpt=connected"
    assert reply.headers["referrer-policy"] == "no-referrer"
    assert "example-code" not in reply.text
    assert client.get(PREFIX + "/status").json()["connected"]
    assert client.post(PREFIX + "/disconnect", headers={"Origin": ORIGIN}).status_code == 303
    local_plan.disconnect.assert_awaited_once()


def test_only_loopback_origin_can_change_state_or_call_ai(local_plan):
    client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    for endpoint in ("/start", "/disconnect"):
        assert client.post(PREFIX + endpoint).status_code == 403
        assert client.post(PREFIX + endpoint, headers={"Origin": "https://other.invalid"}).status_code == 403
    assert client.post("/api/items/evaluate", json={}, headers={"Origin": "null"}).status_code == 403
    assert client.get(PREFIX + "/status", headers={"Host": "localhost:8080"}).status_code == 403
    local_plan.begin.assert_not_called()
    local_plan.disconnect.assert_not_awaited()


def test_callback_drops_duplicate_params_and_validates_cancel_state(local_plan):
    client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    reply = client.get(PREFIX + "/callback?state=a&state=b&code=c")
    assert reply.headers["location"] == "/?chatgpt=failed&chatgpt_reason=callback"
    local_plan.complete.assert_not_awaited()
    reply = client.get(PREFIX + "/callback?error=access_denied&state=synthetic")
    local_plan.cancel.assert_called_once_with("synthetic")
    assert reply.headers["location"] == "/?chatgpt=cancelled"


def test_api_key_mode_leaves_existing_network_access_unchanged(local_plan, monkeypatch):
    monkeypatch.setenv("POE2_AI_PROVIDER", "api_key")
    get_settings.cache_clear()
    client = TestClient(app, base_url="http://portainer.lan:8080", follow_redirects=False)
    assert client.get(PREFIX + "/status").json() == {"mode": "api_key", "connected": False}
    assert client.post(PREFIX + "/start").status_code == 404
    local_plan.connected.assert_not_called()
    local_plan.begin.assert_not_called()


def test_no_silent_api_key_fallback(local_plan):
    from app.evaluation.provider import EvaluationProviderError

    with pytest.raises(EvaluationProviderError) as caught:
        get_evaluation_provider()
    assert caught.value.code == "chatgpt_not_connected"


def test_both_evaluation_paths_use_same_plan_client(local_plan):
    from app.evaluation.chatgpt_responses import ChatGPTResponsesClient
    from app.planner.service import get_planner_provider

    local_plan.connected.return_value = True
    provider = get_evaluation_provider()
    assert isinstance(provider.client, ChatGPTResponsesClient)
    assert provider is get_planner_provider()


def test_unrestricted_binding_does_not_enable_a_chatgpt_session(local_plan, monkeypatch):
    monkeypatch.setenv("POE2_BIND_ADDRESS", "0.0.0.0")
    get_settings.cache_clear()
    client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    assert client.get(PREFIX + "/status").json()["mode"] == "configuration_error"
    assert client.post(PREFIX + "/start", headers={"Origin": ORIGIN}).status_code == 404
    local_plan.begin.assert_not_called()


def test_item_and_upgrade_endpoints_with_streamed_plan_response(local_plan, monkeypatch, tmp_path):
    import json

    import httpx
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.api.routes import database
    from app.builds.registry import DEFAULT_BUILD_ID
    from app.db.models import Base
    from app.equipment.service import replace_equipment
    from app.evaluation import chatgpt_responses
    from app.planner.routes import planner_database
    from tests.build_seed import seed_builtin_builds
    from tests.test_evaluation import result

    engine = create_engine(f"sqlite:///{tmp_path / 'e2e.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    raw = (Path(__file__).parent / "fixtures/rare_wand.txt").read_text()
    with factory() as db:
        seed_builtin_builds(db)
        replace_equipment(db, "wand", raw)

    async def override():
        with factory() as db:
            yield db

    calls = []

    def remote(request):
        assert request.headers["Authorization"] == "Bearer test-access"
        if request.method == "GET":
            return httpx.Response(200, json={
                "models": [{"slug": "gpt-6.2-sol", "visibility": "list"}],
            })
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["store"] is False
        assert "max_output_tokens" not in payload
        name = payload["text"]["format"]["name"]
        calls.append(name)
        answer = result().model_dump() if name == "EvaluationResult" else {
            "priorities": [], "missing_data": [], "offer_result": None,
        }
        completed = {"type": "response.completed", "response": {
            "model": payload["model"], "status": "completed", "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": json.dumps(answer)}],
            }],
        }}
        return httpx.Response(
            200, text="data: " + json.dumps(completed) + "\n\n",
            headers={"content-type": "text/event-stream"},
        )

    real_client = chatgpt_responses.ChatGPTResponsesClient
    monkeypatch.setattr(chatgpt_responses, "ChatGPTResponsesClient", lambda *args, **kw: real_client(
        *args, **kw, transport=httpx.MockTransport(remote),
    ))
    monkeypatch.setitem(app.dependency_overrides, database, override)
    monkeypatch.setitem(app.dependency_overrides, planner_database, override)
    monkeypatch.setenv("CHATGPT_PLAN_MODEL", "gpt-6.2-sol")
    get_settings.cache_clear()
    local_plan.connected.return_value = True
    headers = {"Origin": ORIGIN}
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            response = client.post("/api/items/evaluate", headers=headers, json={
                "raw_text": raw, "target_slot": "wand", "build_id": DEFAULT_BUILD_ID,
            })
            assert response.status_code == 200
            assert response.json()["evaluation"]["recommendation"] == "better"
            plan = client.post(f"/api/builds/{DEFAULT_BUILD_ID}/upgrade-plan", headers=headers,
                               json={"budget": 1, "currency": "divine"})
            assert plan.status_code == 200
            assert plan.json()["priorities"] == []
        assert calls == ["EvaluationResult", "UpgradePlan"]
    finally:
        engine.dispose()


def test_callback_shows_safe_error_code_only(local_plan, caplog):
    from app.core.chatgpt_plan import ChatGPTPlanError

    local_plan.complete.side_effect = ChatGPTPlanError(
        "chatgpt_invalid_oauth", "private-error-detail", phase="token-code-rejected"
    )
    client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    response = client.get(PREFIX + "/callback?state=synthetic&code=sensitive-code")
    assert response.headers["location"] == "/?chatgpt=failed&chatgpt_reason=token-code-rejected"
    assert "private-error-detail" not in caplog.text
    assert "sensitive-code" not in caplog.text
