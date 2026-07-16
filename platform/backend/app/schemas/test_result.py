from pydantic import BaseModel


class ResultSummary(BaseModel):
    id: int
    technology: str
    band: str
    channel_label: str | None
    scenario: str
    is_reference: bool
    iteration: int
    sensitivity_dbm: float
    desense_db: float | None
    reference_sensitivity_dbm: float | None
    sweep_data_json: str | None
    attach_status: str | None
    retry_count: int
    failure_reason: str | None
    floor_hit: bool
    censored_type: str | None

    model_config = {"from_attributes": True}
