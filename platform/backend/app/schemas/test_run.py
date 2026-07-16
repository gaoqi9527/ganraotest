from pydantic import BaseModel
from datetime import datetime


class TestRunCreate(BaseModel):
    project_id: str
    test_plan_id: str
    phone_serial: str
    phone_model: str | None = None
    callbox_name: str
    notes: str | None = None


class TestRunStatus(BaseModel):
    id: str
    status: str
    progress_pct: float = 0.0
    current_band: str | None = None
    current_scenario: str | None = None
    elapsed_s: float = 0.0
    message: str | None = None
    resume_count: int = 0
    last_resume_at: datetime | None = None
    last_resume_include_failed: bool = False

    model_config = {"from_attributes": True}
