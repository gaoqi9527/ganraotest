"""User preference endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.app_settings import (
    get_export_dir_setting,
    pick_export_dir_dialog,
    set_export_dir,
)

router = APIRouter()


class ExportDirBody(BaseModel):
    path: str = Field(..., min_length=1, description="Excel 自动保存目录")


@router.get("/export-dir")
def read_export_dir():
    """读取当前 Excel 自动保存目录。"""
    path = get_export_dir_setting()
    return {"path": path}


@router.put("/export-dir")
def update_export_dir(body: ExportDirBody):
    """设置 Excel 自动保存目录。"""
    try:
        saved = set_export_dir(body.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"path": saved}


@router.post("/export-dir/browse")
async def browse_export_dir():
    """打开系统文件夹选择窗口并保存所选路径。"""
    initial = get_export_dir_setting()
    try:
        selected = await asyncio.to_thread(pick_export_dir_dialog, initial)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"无法打开文件夹选择窗口：{exc}") from exc
    if not selected:
        return {"path": initial, "selected": False}
    return {"path": selected, "selected": True}
