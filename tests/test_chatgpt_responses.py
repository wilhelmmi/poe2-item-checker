import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import BaseModel

import app.evaluation.chatgpt_responses as adapter
from app.core.chatgpt_plan import ChatGPTPlanError
from app.evaluation.chatgpt_responses import ChatGPTResponsesClient, ChatGPTResponsesError
from app.evaluation.provider import EvaluationProviderError


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Example(BaseModel):
    answer: str
    extra: str | None = None


async def bearer() -> str:
    return "test-bearer-credential"


class Chunked(httpx.AsyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def sse(*events: dict, line_ending: bytes = b"\n") -> bytes:
    return b"".join(
        b"data: " + json.dumps(event, ensure_ascii=False).encode() + line_ending * 2
        for event in events
    )


def success(answer: str = "Stab besser") -> dict:
    item = {
        "type": "output_text",
        "text": json.dumps({"answer": answer, "extra": None}, ensure_ascii=False),
    }
    return {
        "type": "response.completed",
        "response": {
            "status": "completed", "model": "gpt-6.2-sol-2026-12-01",
            "output": [{"type": "message", "content": [item]}],
            "usage": {"input_tokens": 25, "output_tokens": 10},
        },
    }


async def parse(client: ChatGPTResponsesClient):  # noqa: ANN201
    return await client.responses.parse(
        model="generic-provider-label",
        instructions="Use the item facts.",
        input=[{"role": "system", "content": "System guidance"}, {"role": "user", "content": "Item"}],
        text_format=Example, reasoning={"effort": "low"},
        max_output_tokens=800, store=True,
    )


@pytest.mark.anyio
async def test_streams_public_responses_with_plan_contract_and_strict_schema() -> None:
    data = b"\xef\xbb\xbf: heartbeat\r\n\r\n" + sse(
        {"type": "response.output_text.delta", "delta": "ignored in favor of final output"},
        success("Rüstung verbessert"),
        line_ending=b"\r\n",
    )
    stream = Chunked(*(data[i:i + 3] for i in range(0, len(data), 3)))

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer test-bearer-credential"
        assert request.headers["accept-encoding"] == "identity"
        assert request.headers["accept"] == "text/event-stream"
        payload = json.loads(request.content)
        assert payload["model"] == "gpt-6.2-sol"
        assert payload["stream"] is True and payload["store"] is False
        assert payload["input"][0]["role"] == "developer"
        assert "max_output_tokens" not in payload
        assert payload["reasoning"] == {"effort": "low"}
        assert payload["text"]["format"]["type"] == "json_schema"
        schema = payload["text"]["format"]["schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == {"answer", "extra"}
        return httpx.Response(200, stream=stream, headers={"Content-Type": "text/event-stream; charset=utf-8"})

    result = await parse(ChatGPTResponsesClient(
        bearer, model="gpt-6.2-sol", timeout=1, transport=httpx.MockTransport(handler),
    ))
    assert result.output_parsed == Example(answer="Rüstung verbessert")
    assert result.model == "gpt-6.2-sol-2026-12-01"
    assert result.usage and result.usage.input_tokens == 25 and result.usage.output_tokens == 10
    assert stream.closed


@pytest.mark.anyio
async def test_discovers_eligible_model_and_refreshes_when_token_changes() -> None:
    catalog_calls = []
    selections = []
    state = {"token": "account1"}

    async def current() -> str:
        return state["token"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert str(request.url) == "https://api.openai.com/v1/models"
            token = request.headers["Authorization"]
            catalog_calls.append(token)
            return httpx.Response(200, json={"models": [
                {"slug": "gpt-6.2-sol", "visibility": "hidden"},
                {"slug": "gpt-6-image", "visibility": "list"},
                {"slug": "gpt-6.1-sol" if token.endswith("1") else "gpt-6-sol", "visibility": "list"},
            ]})
        model = json.loads(request.content)["model"]
        selections.append(model)
        event = success()
        event["response"]["model"] = model
        return httpx.Response(200, content=sse(event), headers={"Content-Type": "text/event-stream"})

    client = ChatGPTResponsesClient(current, timeout=1, transport=httpx.MockTransport(handler))
    assert (await parse(client)).model == "gpt-6.1-sol"
    await parse(client)
    state["token"] = "account2"
    assert (await parse(client)).model == "gpt-6-sol"
    assert catalog_calls == ["Bearer account1", "Bearer account2"]
    assert selections == ["gpt-6.1-sol", "gpt-6.1-sol", "gpt-6-sol"]


@pytest.mark.anyio
async def test_cannot_infer_when_no_account_model_is_available() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, json={"models": [
            {"slug": "gpt-6.2-sol", "visibility": "hidden"},
            {"slug": "gpt-6-image", "visibility": "list"},
        ]})
    with pytest.raises(EvaluationProviderError) as raised:
        await parse(ChatGPTResponsesClient(bearer, timeout=1, transport=httpx.MockTransport(handler)))
    assert raised.value.code == "chatgpt_model_unavailable"


@pytest.mark.parametrize(("status", "body", "code"), [
    (401, {"detail": "private test-bearer-credential"}, "chatgpt_connection_invalid"),
    (403, {"error": {"code": "subscription_sharing_user_not_eligible"}},
     "subscription_sharing_user_not_eligible"),
    (429, {"error": {"code": "subscription_sharing_usage_limit_exceeded"}},
     "subscription_sharing_usage_limit_exceeded"),
    (503, {"detail": "private test-bearer-credential"}, "chatgpt_unavailable"),
])
@pytest.mark.anyio
async def test_maps_limits_and_auth_without_retries_or_private_body(status, body, code) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json=body, headers={"x-request-id": "req_test"})

    client = ChatGPTResponsesClient(
        bearer, model="gpt-6.2-sol", timeout=1, transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ChatGPTResponsesError) as raised:
        await parse(client)
    assert len(calls) == 1
    assert (raised.value.code, raised.value.status_code, raised.value.request_id) == (code, status, "req_test")
    assert "test-bearer-credential" not in raised.value.public_message


@pytest.mark.anyio
async def test_preserves_known_terminal_token_supplier_error_without_posting() -> None:
    async def expired() -> str:
        raise ChatGPTPlanError("chatgpt_login_required", "Bitte neu anmelden.", 401)

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        pytest.fail("No network request without a valid token")

    client = ChatGPTResponsesClient(
        expired, model="gpt-6.2-sol", timeout=1, transport=httpx.MockTransport(unexpected_http),
    )
    with pytest.raises(EvaluationProviderError) as raised:
        await parse(client)
    assert raised.value.code == "chatgpt_login_required"
    assert raised.value.status_code == 401


@pytest.mark.anyio
async def test_can_validate_text_deltas_but_requires_explicit_completion() -> None:
    events = [
        {"type": "response.output_text.delta", "delta": '{"answer":"Stab'},
        {"type": "response.output_text.delta", "delta": ' besser","extra":null}'},
    ]
    outputs = [sse(*events, {"type": "response.completed", "response": {}}), sse(*events)]
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=outputs.pop(0), headers={"Content-Type": "text/event-stream"})
    client = ChatGPTResponsesClient(
        bearer, model="gpt-6.2-sol", timeout=1, transport=httpx.MockTransport(handler),
    )
    assert (await parse(client)).output_parsed.answer == "Stab besser"
    with pytest.raises(EvaluationProviderError) as raised:
        await parse(client)
    assert raised.value.code == "invalid_provider_response"


@pytest.mark.parametrize(("event", "code"), [
    ({"type": "response.incomplete", "response": {}}, "invalid_provider_response"),
    ({"type": "response.failed", "response": {"error": {"code": "subscription_sharing_usage_limit_exceeded"}}},
     "subscription_sharing_usage_limit_exceeded"),
    ({"type": "response.completed", "response": {"output": [
        {"content": [{"type": "refusal", "refusal": "private"}]},
    ]}}, "provider_refusal"),
    ({"type": "response.completed", "response": {"output": [
        {"content": [{"type": "output_text", "text": "{}"}]},
    ]}}, "invalid_provider_response"),
])
@pytest.mark.anyio
async def test_handles_terminal_error_event(event, code) -> None:
    wire = httpx.MockTransport(lambda _: httpx.Response(
        200, content=sse(event), headers={"Content-Type": "text/event-stream"},
    ))
    with pytest.raises(EvaluationProviderError) as raised:
        await parse(ChatGPTResponsesClient(bearer, model="gpt-6.2-sol", timeout=1, transport=wire))
    assert raised.value.code == code


@pytest.mark.anyio
async def test_rejects_oversized_stream_and_never_redirects(monkeypatch) -> None:
    monkeypatch.setattr(adapter, "_MAX_STREAM", 20)
    calls = []
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(200, content=sse(success()), headers={"Content-Type": "text/event-stream"})
        return httpx.Response(307, headers={"location": "https://other.invalid"})
    client = ChatGPTResponsesClient(
        bearer, model="gpt-6.2-sol", timeout=1, transport=httpx.MockTransport(handler),
    )
    with pytest.raises(EvaluationProviderError) as oversized:
        await parse(client)
    assert oversized.value.code == "invalid_provider_response"
    with pytest.raises(EvaluationProviderError):
        await parse(client)
    assert calls == ["https://api.openai.com/v1/responses"] * 2


@pytest.mark.anyio
async def test_overall_timeout_applies_to_stream_and_closes_it() -> None:
    class Slow(Chunked):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            while True:
                await asyncio.sleep(0.003)
                yield b": heartbeat\n\n"

    slow = Slow()
    wire = httpx.MockTransport(lambda _: httpx.Response(
        200, stream=slow, headers={"Content-Type": "text/event-stream"},
    ))
    with pytest.raises(EvaluationProviderError) as raised:
        await parse(ChatGPTResponsesClient(bearer, model="gpt-6.2-sol", timeout=0.025, transport=wire))
    assert raised.value.status_code == 504
    assert slow.closed


@pytest.mark.anyio
async def test_item_comparison_and_upgrade_plan_routes_use_stream_adapter(
    tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.api.routes as item_routes
    import app.planner.routes as plan_routes
    from app.builds.registry import DEFAULT_BUILD_ID
    from app.db.models import Base
    from app.equipment.service import replace_equipment
    from app.evaluation.openai_provider import OpenAIEvaluationProvider
    from app.main import app
    from tests.build_seed import seed_builtin_builds

    raw = (Path(__file__).parent / "fixtures" / "rare_wand.txt").read_text()
    engine = create_engine(f"sqlite:///{tmp_path / 'plan.db'}")
    Base.metadata.create_all(engine)
    database = sessionmaker(bind=engine, expire_on_commit=False)
    with database() as db:
        seed_builtin_builds(db)
        replace_equipment(db, "wand", raw)

    async def override():
        with database() as db:
            yield db

    schema_names = []
    def handler(request: httpx.Request) -> httpx.Response:
        shape = json.loads(request.content)["text"]["format"]["name"]
        schema_names.append(shape)
        if shape == "EvaluationResult":
            answer = {
                "recommendation": "better", "confidence": "high", "reasons": ["Relevante Werte."],
                "warnings": [], "verdict": "upgrade", "current_item_name": "Alt",
                "new_item_name": "Neu", "gains": [], "losses": [],
                "impacts": {"damage": "better", "defensive": "similar",
                            "resistances": "similar", "utility": "similar"},
                "clear_recommendation": "Das neue Item ausrüsten.",
                "recommended_target_slot": None,
            }
        else:
            assert shape == "UpgradePlan"
            answer = {
                "priorities": [{"slot": "wand", "reason": "Wirkt auf den Hauptskill.",
                                "must_keep": [], "search_filters": [], "nice_to_have": []}],
                "missing_data": [], "offer_result": None,
            }
        completed = success()
        completed["response"]["output"][0]["content"][0]["text"] = json.dumps(answer)
        return httpx.Response(
            200, content=sse(completed), headers={"Content-Type": "text/event-stream"},
        )

    responses = ChatGPTResponsesClient(
        bearer, model="gpt-6.2-sol", timeout=1, transport=httpx.MockTransport(handler),
    )
    provider = OpenAIEvaluationProvider(
        api_key="", model="gpt-6.2-sol", reasoning_effort="low", timeout=1, max_retries=0,
        max_input_chars=50_000, max_output_tokens=3_000, rate_limit_per_minute=10,
        client=responses,
    )
    monkeypatch.setattr(item_routes, "get_evaluation_provider", lambda: provider)
    monkeypatch.setattr(plan_routes, "get_planner_provider", lambda: provider)
    app.dependency_overrides[item_routes.database] = override
    app.dependency_overrides[plan_routes.planner_database] = override
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as api:
            evaluation = await api.post(
                "/api/items/evaluate", json={"raw_text": raw, "target_slot": "wand"},
            )
            plan = await api.post(
                f"/api/builds/{DEFAULT_BUILD_ID}/upgrade-plan",
                json={"budget": 10, "currency": "exalted"},
            )
    finally:
        app.dependency_overrides.pop(item_routes.database, None)
        app.dependency_overrides.pop(plan_routes.planner_database, None)
        engine.dispose()

    assert evaluation.status_code == 200 and evaluation.json()["evaluation"]["verdict"] == "upgrade"
    assert plan.status_code == 200 and plan.json()["priorities"][0]["slot"] == "wand"
    assert schema_names == ["EvaluationResult", "UpgradePlan"]
