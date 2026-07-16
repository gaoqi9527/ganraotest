"""Excel export endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse, Response
from sqlalchemy.orm import Session
from io import BytesIO
from app.models import get_db
from app.services.export_service import ExportService

router = APIRouter()


@router.get("/run/{run_id}")
def export_run(run_id: str, db: Session = Depends(get_db)):
    """Export a test run's results to Excel."""
    exporter = ExportService()
    try:
        excel_bytes = exporter.export_run(db, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return StreamingResponse(
        BytesIO(excel_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=desense_{run_id[:8]}.xlsx"},
    )


@router.get("/run/{run_id}/sensitivity.xlsx")
def export_sensitivity_workbook(run_id: str, db: Session = Depends(get_db)):
    """导出一个 Excel：最终灵敏度与带系统时间的测试过程 Log。"""
    exporter = ExportService()
    try:
        excel_bytes = exporter.export_sensitivity_workbook(db, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return StreamingResponse(
        BytesIO(excel_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=sensitivity_{run_id[:8]}.xlsx"},
    )


@router.get("/run/{run_id}/search_log.csv")
def export_run_search_log_csv(run_id: str, db: Session = Depends(get_db)):
    """导出 TestRun 最终探底结果 CSV（band / dl_channel / power_dbm）。过程点在 search_log。"""
    exporter = ExportService()
    try:
        csv_text = exporter.export_search_log_csv(db, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=csv_text.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=sensitivity_{run_id[:8]}.csv"},
    )


@router.get("/task/{task_id}/search_log.csv")
def export_task_search_log_csv(task_id: int, db: Session = Depends(get_db)):
    """导出单个 Task 最终探底结果 CSV（band / dl_channel / power_dbm）。过程点在 search_log。"""
    exporter = ExportService()
    try:
        csv_text = exporter.export_task_search_log_csv(db, task_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=csv_text.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=task_{task_id}_sensitivity.csv"},
    )
