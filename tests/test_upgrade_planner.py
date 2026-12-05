import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.builds.registry import DEFAULT_BUILD_ID, get_builtin_build
from app.db.models import Base, CharacterProfile, EquipmentSlot, Item
from app.equipment.service import replace_equipment
from app.evaluation.provider import EvaluationProviderError
from app.planner import routes
from app.planner.schemas import OfferAssessment, OfferResult, Priority, UpgradePlan, UpgradePlanRequest
from app.planner.service import make_upgrade_plan
from app.schemas.management import SLOTS, EquipmentResponse
from tests.build_seed import seed_builtin_builds

RING = """Item Class: Rings
Rarity: Rare
Grim Circle
Amethyst Ring
--------
Item Level: 70
--------
+58 to maximum Life
+27% to Fire Resistance"""
BOOTS = """Item Class: Boots
Rarity: Rare
Swift Step
Sorcerer Boots
--------
Item Level: 65
--------
25% increased Movement Speed
+20 to maximum Life"""


@pytest.fixture
def anyio_backend():
    return "asyncio"


def priority(slot):
    return Priority(
        slot=slot, reason="Mehr Leben und Resistenzen.", must_keep=["Leben"],
        search_filters=["Feuerwiderstand"], nice_to_have=["Mana"],
    )


def mock_provider(result):
    return SimpleNamespace(
        model="mock", reasoning_effort="low", max_output_tokens=3000, max_input_chars=20000,
        limiter=SimpleNamespace(acquire=AsyncMock()),
        client=SimpleNamespace(responses=SimpleNamespace(
            parse=AsyncMock(return_value=SimpleNamespace(output_parsed=result))
        ))
    )


@pytest.mark.parametrize("data", [
    {"budget": 0, "currency": "divine"},
    {"budget": float("inf"), "currency": "divine"},
    {"budget": True, "currency": "divine"},
    {"budget": 4, "currency": "chaos"},
    {"budget": 4, "currency": "divine", "offers": [{"raw_text": RING, "price": 1}]},
    {"budget": 4, "currency": "divine", "slot": "ring_1",
     "offers": [{"raw_text": RING, "price": float("nan")}]},
    {"budget": 4, "currency": "divine", "slot": "ring_1",
     "offers": [{"raw_text": RING, "price": 1}] * 4},
])
def test_request_validation(data):
    with pytest.raises(ValidationError):
        UpgradePlanRequest.model_validate(data)


@pytest.mark.anyio
async def test_filters_wrong_slot_and_over_budget_before_provider_call():
    request = UpgradePlanRequest.model_validate({
        "budget": 10, "currency": "exalted", "slot": "ring_1",
        "offers": [{"raw_text": RING, "price": 10}, {"raw_text": RING, "price": 11},
                   {"raw_text": BOOTS, "price": 5}],
    })
    provider = mock_provider(UpgradePlan(
        priorities=[priority(slot) for slot in ("charm_2", "ring_1", "ring_1",
                                                "boots", "amulet", "wand")],
        missing_data=[],
        offer_result=OfferResult(best_index=1, reason="Unbelegt", assessments=[
            OfferAssessment(index=0, verdict="buy", reason="Leben und Feuerwiderstand."),
            OfferAssessment(index=1, verdict="buy", reason="Nicht zulässig."),
            OfferAssessment(index=2, verdict="buy", reason="Nicht zulässig."),
        ]),
    ))
    result = await make_upgrade_plan(
        provider, build=get_builtin_build(DEFAULT_BUILD_ID), request=request,
        equipment=EquipmentResponse(slots=dict.fromkeys(SLOTS)),
    )
    outbound = provider.client.responses.parse
    outbound.assert_awaited_once()
    provider.limiter.acquire.assert_awaited_once()
    data = json.loads(outbound.call_args.kwargs["input"][0]["content"])
    assert outbound.call_args.kwargs["store"] is False
    assert "tools" not in outbound.call_args.kwargs
    assert [offer["index"] for offer in data["eligible_offers"]] == [0]
    assert "raw_text" not in data["eligible_offers"][0]["item"]
    assert "source_url" not in data["build"]
    assert [entry.slot for entry in result.priorities] == ["ring_1", "boots", "amulet"]
    assert result.offer_result.best_index is None
    assert [entry.verdict for entry in result.offer_result.assessments] == ["maybe", "skip", "skip"]
    assert "Vergleichsitem" in result.offer_result.assessments[0].reason
    assert "Budget" in result.offer_result.assessments[1].reason
    assert "Itemklasse" in result.offer_result.assessments[2].reason


@pytest.mark.anyio
async def test_route_uses_selected_build_does_not_create_profile_or_write(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'planner.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    other_build = "deadrabb1t-chaos-dot-lich-starter-v1"
    with factory() as db:
        seed_builtin_builds(db)
        replace_equipment(db, "ring_1", RING, other_build)
        before_items = db.scalar(select(func.count()).select_from(Item))
        before_slots = db.scalar(select(func.count()).select_from(EquipmentSlot))
        before_profiles = db.scalar(select(func.count()).select_from(CharacterProfile))
    provider = mock_provider(UpgradePlan(priorities=[], missing_data=[], offer_result=None))
    monkeypatch.setattr(routes, "get_planner_provider", lambda: provider)

    async def override():
        with factory() as db:
            yield db

    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    app.dependency_overrides[routes.planner_database] = override
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        input_data = {"budget": 10, "currency": "divine"}
        unknown = await client.post("/api/builds/unknown/upgrade-plan", json=input_data)
        assert unknown.status_code == 404
        response = await client.post(f"/api/builds/{DEFAULT_BUILD_ID}/upgrade-plan", json=input_data)
        assert response.status_code == 200
        assert response.json()["offer_result"] is None
        assert response.json()["missing_data"]
    outbound = provider.client.responses.parse
    outbound.assert_awaited_once()
    data = json.loads(outbound.call_args.kwargs["input"][0]["content"])
    assert data["equipped_slots"]["ring_1"] is None
    assert not any("profile" in key for key in data)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Item)) == before_items
        assert db.scalar(select(func.count()).select_from(EquipmentSlot)) == before_slots
        assert db.scalar(select(func.count()).select_from(CharacterProfile)) == before_profiles
    engine.dispose()


@pytest.mark.anyio
async def test_missing_structured_model_output_is_not_returned():
    with pytest.raises(EvaluationProviderError, match="invalid_provider_response"):
        await make_upgrade_plan(
            mock_provider(None), build=get_builtin_build(DEFAULT_BUILD_ID),
            request=UpgradePlanRequest(budget=1, currency="divine"),
            equipment=EquipmentResponse(slots=dict.fromkeys(SLOTS)),
        )


def test_application_registers_upgrade_plan_api():
    from app.main import app

    assert "post" in app.openapi()["paths"]["/api/builds/{build_id}/upgrade-plan"]
