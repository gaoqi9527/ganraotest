"""Results query endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.models import get_db, TestResult

router = APIRouter()


@router.get("/run/{run_id}")
def get_results(run_id: str, db: Session = Depends(get_db)):
    results = (
        db.query(TestResult)
        .filter_by(test_run_id=run_id)
        .order_by(TestResult.technology, TestResult.band, TestResult.channel_label, TestResult.scenario)
        .all()
    )
    return results


@router.get("/run/{run_id}/summary")
def get_summary(run_id: str, db: Session = Depends(get_db)):
    """Return desense summary grouped by band and scenario."""
    results = db.query(TestResult).filter_by(test_run_id=run_id).all()
    summary = {}
    for r in results:
        channel = r.channel_label or "M"
        key = f"{r.technology}-{r.band}-{channel}"
        if key not in summary:
            summary[key] = {
                "technology": r.technology,
                "band": r.band,
                "channel_label": channel,
                "scenarios": {},
            }
        summary[key]["scenarios"][r.scenario] = {
            "sensitivity_dbm": r.sensitivity_dbm,
            "desense_db": r.desense_db,
            "reference_sensitivity_dbm": r.reference_sensitivity_dbm,
            "attach_status": r.attach_status,
            "retry_count": r.retry_count,
            "failure_reason": r.failure_reason,
            "floor_hit": r.floor_hit,
            "censored_type": r.censored_type,
        }
    return list(summary.values())
