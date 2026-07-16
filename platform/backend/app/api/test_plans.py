"""Test Plan CRUD endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.models import get_db, TestPlan
from app.schemas.test_plan import TestPlanCreate, TestPlanResponse

router = APIRouter()


@router.get("/", response_model=list[TestPlanResponse])
def list_plans(db: Session = Depends(get_db)):
    return db.query(TestPlan).order_by(TestPlan.updated_at.desc()).all()


@router.post("/", response_model=TestPlanResponse, status_code=201)
def create_plan(data: TestPlanCreate, db: Session = Depends(get_db)):
    plan = TestPlan(
        project_id=data.project_id,
        name=data.name,
        description=data.description,
        yaml_config=data.yaml_config,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


@router.get("/{plan_id}", response_model=TestPlanResponse)
def get_plan(plan_id: str, db: Session = Depends(get_db)):
    plan = db.query(TestPlan).filter_by(id=plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Test plan not found")
    return plan


@router.put("/{plan_id}", response_model=TestPlanResponse)
def update_plan(plan_id: str, data: TestPlanCreate, db: Session = Depends(get_db)):
    plan = db.query(TestPlan).filter_by(id=plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Test plan not found")
    plan.name = data.name
    plan.description = data.description
    plan.yaml_config = data.yaml_config
    plan.project_id = data.project_id
    db.commit()
    db.refresh(plan)
    return plan


@router.delete("/{plan_id}", status_code=204)
def delete_plan(plan_id: str, db: Session = Depends(get_db)):
    plan = db.query(TestPlan).filter_by(id=plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Test plan not found")
    db.delete(plan)
    db.commit()
