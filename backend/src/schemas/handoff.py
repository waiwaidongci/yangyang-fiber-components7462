from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.contract import IDENTIFIER


class CorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    bale: str = Field(min_length=1, max_length=48, pattern=IDENTIFIER)
    confirmed: bool
    evidence: str = Field(min_length=8, max_length=600)


class CorrectionItem(BaseModel):
    id: UUID
    dataset_id: UUID
    bale: str
    confirmed: bool
    evidence: str
    ledger_seq: int
    posted_by: str
    created_at: datetime


class HoldState(BaseModel):
    on_hold: bool
    contaminated_bales: list[str]


class CorrectionResult(BaseModel):
    correction: CorrectionItem
    changed: bool
    hold: HoldState


class DrawInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    shift: str = Field(min_length=1, max_length=80, pattern=IDENTIFIER)
