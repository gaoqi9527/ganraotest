"""API route aggregation."""

from fastapi import APIRouter
from app.api import projects, test_plans, test_runs, results, instruments, devices, events, export, lab, settings

api_router = APIRouter()
api_router.include_router(projects.router, prefix="/projects", tags=["Projects"])
api_router.include_router(test_plans.router, prefix="/test-plans", tags=["Test Plans"])
api_router.include_router(test_runs.router, prefix="/test-runs", tags=["Test Runs"])
api_router.include_router(results.router, prefix="/results", tags=["Results"])
api_router.include_router(instruments.router, prefix="/instruments", tags=["Instruments"])
api_router.include_router(lab.router, prefix="/lab", tags=["Lab"])
api_router.include_router(devices.router, prefix="/devices", tags=["Devices"])
api_router.include_router(events.router, prefix="/events", tags=["Events"])
api_router.include_router(export.router, prefix="/export", tags=["Export"])
api_router.include_router(settings.router, prefix="/settings", tags=["Settings"])
