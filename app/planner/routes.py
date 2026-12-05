from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.builds.service import get_any_build
from app.db.session import SessionLocal
from app.equipment.service import equipment_response
from app.evaluation.provider import EvaluationProviderError
from app.planner.schemas import UpgradePlan, UpgradePlanRequest
from app.planner.service import get_planner_provider, make_upgrade_plan

router = APIRouter()


async def planner_database() -> AsyncIterator[Session]:
    with SessionLocal() as db:
        yield db


@router.post("/builds/{build_id}/upgrade-plan", response_model=UpgradePlan)
async def upgrade_plan(
    build_id: str, data: UpgradePlanRequest, db: Session = Depends(planner_database)
) -> UpgradePlan:
    try:
        build = get_any_build(db, build_id)
    except ValueError as exc:
        raise HTTPException(404, detail={
            "code": "unknown_build", "message": "Der Build ist nicht verfügbar.",
        }) from exc
    equipment = equipment_response(db, build_id)
    db.rollback()  # Release the read transaction before waiting on a remote request.
    try:
        return await make_upgrade_plan(
            get_planner_provider(), build=build, equipment=equipment, request=data
        )
    except EvaluationProviderError as exc:
        raise HTTPException(exc.status_code, detail={
            "code": exc.code, "message": exc.public_message,
        }) from exc
