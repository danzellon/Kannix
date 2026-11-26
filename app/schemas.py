from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EnrollmentRequest(BaseModel):
    company_global_id: UUID
    company_name: str = Field(min_length=1, max_length=200)
    branch_global_id: UUID
    branch_name: str = Field(min_length=1, max_length=200)
    device_global_id: UUID
    device_name: str = Field(min_length=1, max_length=200)
    generation: UUID


class EventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    event_type: str = Field(min_length=1, max_length=80)
    event_version: int = Field(ge=1)
    company_global_id: UUID
    branch_global_id: UUID
    device_global_id: UUID
    device_generation: UUID
    device_sequence: int = Field(gt=0)
    entity_type: str = Field(min_length=1, max_length=80)
    entity_global_id: UUID
    occurred_at_utc: datetime
    payload: dict[str, Any]
