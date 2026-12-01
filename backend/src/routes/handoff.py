from uuid import UUID

from fastapi import APIRouter, Depends

from src.enums import Role
from src.principal import current_user, require
from src.schemas.handoff import CorrectionInput, CorrectionResult, DrawInput, HoldState
from src.services import handoff


router = APIRouter(tags=["Corrections and handoff"])


@router.post("/fiber-spectra/{dataset_id}/corrections", response_model=CorrectionResult, status_code=201)
def correct_bale(dataset_id: UUID, data: CorrectionInput, user=Depends(require(Role.REVIEWER))):
    return handoff.record_correction(dataset_id, data.bale, data.confirmed, data.evidence, user["id"])


@router.get("/fiber-spectra/{dataset_id}/hold", response_model=HoldState)
def read_hold(dataset_id: UUID, _user=Depends(current_user)):
    return handoff.hold(dataset_id)


@router.post("/runs/{run_id}/draw", status_code=201)
def draw_basis(run_id: UUID, data: DrawInput, user=Depends(require(Role.ANALYST))):
    return handoff.draw(run_id, data.shift, user["id"])


@router.get("/draws/{draw_id}/handoff")
def read_handoff(draw_id: UUID, _user=Depends(current_user)):
    return handoff.handoff_view(draw_id)
