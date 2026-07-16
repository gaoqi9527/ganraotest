from datetime import datetime
from pydantic import BaseModel, field_serializer


class TestPlanCreate(BaseModel):
    project_id: str
    name: str
    description: str | None = None
    yaml_config: str


class TestPlanResponse(BaseModel):
    id: str
    project_id: str
    name: str
    description: str | None
    yaml_config: str
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def serialize_dt(self, dt: datetime) -> str:
        return dt.isoformat()

    model_config = {"from_attributes": True}
