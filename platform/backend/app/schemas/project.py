from datetime import datetime
from pydantic import BaseModel, field_serializer


class ProjectCreate(BaseModel):
    name: str
    code: str
    description: str | None = None


class ProjectResponse(BaseModel):
    id: str
    name: str
    code: str
    description: str | None
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def serialize_dt(self, dt: datetime) -> str:
        return dt.isoformat()

    model_config = {"from_attributes": True}
