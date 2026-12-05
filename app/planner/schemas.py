from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from app.schemas.management import Slot, StrictModel

Money = Annotated[float, Field(gt=0, le=1_000_000_000, allow_inf_nan=False, strict=True)]
ItemText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]


class TradeOffer(StrictModel):
    raw_text: ItemText
    price: Money


class UpgradePlanRequest(StrictModel):
    budget: Money
    currency: Literal["exalted", "divine"]
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    slot: Slot | None = None
    offers: list[TradeOffer] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def require_slot_for_offers(self) -> "UpgradePlanRequest":
        if self.offers and self.slot is None:
            raise ValueError("Für Angebote muss ein Ausrüstungsslot ausgewählt werden.")
        return self


class Priority(StrictModel):
    slot: Slot
    reason: str
    must_keep: list[str]
    search_filters: list[str]
    nice_to_have: list[str]


class OfferAssessment(StrictModel):
    index: int
    verdict: Literal["buy", "skip", "maybe"]
    reason: str


class OfferResult(StrictModel):
    best_index: int | None
    reason: str
    assessments: list[OfferAssessment]


class UpgradePlan(StrictModel):
    priorities: list[Priority]
    missing_data: list[str]
    offer_result: OfferResult | None
