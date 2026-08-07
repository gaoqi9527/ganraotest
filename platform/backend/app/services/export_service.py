"""Excel export using openpyxl."""

import csv
import json
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from sqlalchemy.orm import Session
from sqlalchemy import func
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from app.models import EventLog, SearchLog, TestRun, TestResult, TaskRecord
from app.services.app_settings import get_export_dir
from app.services.task_persistence import search_log_to_points

# 以下场景在 Excel / 汇总表中相对亮屏(screen_on)计算差值，其余相对灭屏(screen_off)。
SCREEN_ON_DIFFERENCE_SCENARIOS = frozenset({
    "cpu_stress",
    "front_camera",
    "rear_camera",
    "wide_preview",
    "tele_preview",
})


def difference_baseline_scenario(scenario: str) -> str | None:
    if scenario == "screen_off":
        return None
    if scenario in SCREEN_ON_DIFFERENCE_SCENARIOS:
        return "screen_on"
    return "screen_off"


def difference_column_label(scenario: str) -> str:
    if scenario in SCREEN_ON_DIFFERENCE_SCENARIOS:
        return f"{scenario} 相对亮屏差值(dB)"
    return f"{scenario} 相对灭屏差值(dB)"


class ExportService:
    """Generate formatted Excel workbooks from test results."""

    HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
    PASS_FILL = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    FAIL_FILL = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    WARN_FILL = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
    THIN_BORDER = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    @staticmethod
    def _desense_difference_fill(diff: float) -> PatternFill | None:
        """场景相对基准差值着色：绿 (-2,2)，黄 (-4,-2]∪[2,4)，红 ≤-4 或 ≥4。"""
        if diff > -2 and diff < 2:
            return ExportService.PASS_FILL
        if (-4 < diff <= -2) or (2 <= diff < 4):
            return ExportService.WARN_FILL
        if diff <= -4 or diff >= 4:
            return ExportService.FAIL_FILL
        return None

    @staticmethod
    def default_export_dir() -> Path:
        return get_export_dir()

    def _run_has_exportable_data(
        self,
        db: Session,
        run_id: str,
        tasks: list[TaskRecord],
    ) -> bool:
        """有最终灵敏度、探底过程点或系统事件之一即可导出。"""
        if any(self._final_power_dbm(db, task) is not None for task in tasks):
            return True
        task_ids = [int(task.id) for task in tasks]
        if task_ids:
            search_count = (
                db.query(func.count(SearchLog.id))
                .filter(SearchLog.task_record_id.in_(task_ids))
                .scalar()
                or 0
            )
            if search_count > 0:
                return True
        event_count = (
            db.query(func.count(EventLog.id))
            .filter_by(test_run_id=run_id)
            .scalar()
            or 0
        )
        return event_count > 0

    @staticmethod
    def _final_power_dbm(db: Session, task: TaskRecord) -> float | None:
        """最终选中灵敏度功率；过程扫点仍只存在 search_log。"""
        if task.result_id:
            result = db.query(TestResult).filter_by(id=task.result_id).first()
            if result is not None:
                return float(result.sensitivity_dbm)
        return None

    def export_search_log_csv(self, db: Session, run_id: str) -> str:
        """导出 TestRun 最终探底结果 CSV（仅 band / dl_channel / power_dbm）。

        扫点过程不写入本 CSV，完整过程数据保留在 search_log 表。
        """
        run = db.query(TestRun).filter_by(id=run_id).first()
        if not run:
            raise ValueError("Run not found")

        tasks = (
            db.query(TaskRecord)
            .filter_by(test_run_id=run_id)
            .order_by(TaskRecord.id)
            .all()
        )
        buf = StringIO()
        writer = csv.writer(buf)
        writer.writerow(["band", "dl_channel", "power_dbm"])
        for task in tasks:
            power = self._final_power_dbm(db, task)
            writer.writerow(
                [
                    task.band,
                    task.dl_channel,
                    "" if power is None else power,
                ]
            )
        return buf.getvalue()

    def export_task_search_log_csv(self, db: Session, task_id: int) -> str:
        """导出单个 Task 最终探底结果 CSV（仅 band / dl_channel / power_dbm）。

        扫点过程不写入本 CSV，完整过程数据保留在 search_log 表。
        """
        task = db.query(TaskRecord).filter_by(id=task_id).first()
        if not task:
            raise ValueError("Task not found")
        power = self._final_power_dbm(db, task)
        buf = StringIO()
        writer = csv.writer(buf)
        writer.writerow(["band", "dl_channel", "power_dbm"])
        writer.writerow(
            [
                task.band,
                task.dl_channel,
                "" if power is None else power,
            ]
        )
        return buf.getvalue()

    def export_sensitivity_workbook(self, db: Session, run_id: str) -> bytes:
        """导出最终灵敏度与完整测试过程 Log 到同一个 Excel 工作簿。"""
        run = db.query(TestRun).filter_by(id=run_id).first()
        if not run:
            raise ValueError("Run not found")

        tasks = (
            db.query(TaskRecord)
            .filter_by(test_run_id=run_id)
            .order_by(TaskRecord.id)
            .all()
        )
        task_by_id = {task.id: task for task in tasks}

        wb = Workbook()
        self._write_final_sensitivity_sheet(wb.active, db, tasks)
        self._write_process_log_sheet(wb, db, run_id, task_by_id)

        output = BytesIO()
        wb.save(output)
        return output.getvalue()

    def save_sensitivity_workbook(
        self,
        db: Session,
        run_id: str,
        output_dir: Path | None = None,
        filename_suffix: str = "",
    ) -> Path | None:
        """将灵敏度 Excel 保存到用户配置的导出目录；无可导出结果时返回 None。"""
        run = db.query(TestRun).filter_by(id=run_id).first()
        if not run:
            return None
        tasks = (
            db.query(TaskRecord)
            .filter_by(test_run_id=run_id)
            .order_by(TaskRecord.id)
            .all()
        )
        if not self._run_has_exportable_data(db, run_id, tasks):
            return None

        target_dir = output_dir or self.default_export_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        suffix = f"_{filename_suffix.strip('_')}" if filename_suffix.strip("_") else ""
        path = target_dir / f"sensitivity_{run_id[:8]}_{ts}{suffix}.xlsx"
        path.write_bytes(self.export_sensitivity_workbook(db, run_id))
        return path

    def _write_final_sensitivity_sheet(self, ws, db: Session, tasks: list[TaskRecord]) -> None:
        """Sheet 1：按频点聚合，各场景的最终功率横向排列。"""
        ws.title = "最终灵敏度"
        scenarios: list[str] = []
        rows_by_channel: dict[tuple[str, int], dict[str, float | None]] = {}

        for task in tasks:
            power = self._final_power_dbm(db, task)
            if power is None:
                continue

            if task.scenario not in scenarios:
                scenarios.append(task.scenario)
            key = (task.band, task.dl_channel)
            row = rows_by_channel.setdefault(key, {})
            # 单信道场景批次每个场景只执行一次；若旧数据存在重复，保留最后一次结果。
            row[task.scenario] = power

        headers = ["band", "dl_channel"]
        for scenario in scenarios:
            headers.append(scenario)
            if difference_baseline_scenario(scenario) is not None:
                headers.append(difference_column_label(scenario))
        self._write_header_row(ws, headers)

        for (band, dl_channel), powers in rows_by_channel.items():
            values: list[str | int | float] = [band, dl_channel]
            for scenario in scenarios:
                power = powers.get(scenario)
                values.append("" if power is None else power)
                baseline_key = difference_baseline_scenario(scenario)
                if baseline_key is not None:
                    baseline_power = powers.get(baseline_key)
                    difference = (
                        round(power - baseline_power, 2)
                        if power is not None and baseline_power is not None
                        else ""
                    )
                    values.append(difference)
            ws.append(values)
            row_idx = ws.max_row
            for col_idx, header in enumerate(headers, start=1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.border = self.THIN_BORDER
                if "差值(dB)" not in header:
                    continue
                value = cell.value
                if isinstance(value, (int, float)):
                    fill = self._desense_difference_fill(float(value))
                    if fill is not None:
                        cell.fill = fill

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws.max_row, 1)}"
        self._set_column_widths(ws, [16, 16, *([22] * (len(headers) - 2))])

    def _write_process_log_sheet(
        self,
        wb: Workbook,
        db: Session,
        run_id: str,
        task_by_id: dict[int, TaskRecord],
    ) -> None:
        """Sheet 2：合并 search_log 探底过程与 event_log 系统事件。"""
        ws = wb.create_sheet("测试过程Log")
        headers = [
            "system_time_utc",
            "log_type",
            "task_id",
            "band",
            "dl_channel",
            "seq",
            "power_dbm",
            "bler",
            "stage",
            "event_category",
            "event_level",
            "message",
            "details",
        ]
        self._write_header_row(ws, headers)

        rows: list[tuple] = []
        search_logs = (
            db.query(SearchLog)
            .filter_by(test_run_id=run_id)
            .order_by(SearchLog.measured_at, SearchLog.id)
            .all()
        )
        for log in search_logs:
            task = task_by_id.get(log.task_record_id)
            rows.append(
                (
                    log.measured_at,
                    [
                        self._format_time(log.measured_at),
                        "search_log",
                        log.task_record_id,
                        task.band if task else "",
                        task.dl_channel if task else "",
                        log.seq,
                        log.power_dbm,
                        log.bler,
                        log.stage or "",
                        "",
                        "",
                        "",
                        log.link_abort_reason or log.extra_json or "",
                    ],
                )
            )

        event_logs = (
            db.query(EventLog)
            .filter_by(test_run_id=run_id)
            .order_by(EventLog.created_at, EventLog.id)
            .all()
        )
        for event in event_logs:
            task = task_by_id.get(event.task_record_id)
            rows.append(
                (
                    event.created_at,
                    [
                        self._format_time(event.created_at),
                        "event_log",
                        event.task_record_id or "",
                        task.band if task else "",
                        task.dl_channel if task else "",
                        "",
                        "",
                        "",
                        "",
                        event.category,
                        event.level,
                        event.message,
                        event.payload_json or "",
                    ],
                )
            )

        for _, values in sorted(rows, key=lambda item: item[0]):
            ws.append(values)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:M{max(ws.max_row, 1)}"
        self._set_column_widths(ws, [22, 14, 10, 12, 14, 8, 14, 12, 14, 18, 14, 46, 46])

    def _write_header_row(self, ws, headers: list[str]) -> None:
        for column, header in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=column, value=header)
            cell.font = self.HEADER_FONT
            cell.fill = self.HEADER_FILL
            cell.border = self.THIN_BORDER
            cell.alignment = Alignment(horizontal="center")

    @staticmethod
    def _format_time(value) -> str:
        if not value:
            return ""
        from datetime import timezone

        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _set_column_widths(ws, widths: list[int]) -> None:
        for column, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(column)].width = width

    def export_run(self, db: Session, run_id: str) -> bytes:
        run = db.query(TestRun).filter_by(id=run_id).first()
        if not run:
            raise ValueError("Run not found")

        results = db.query(TestResult).filter_by(test_run_id=run_id).order_by(
            TestResult.technology,
            TestResult.band,
            TestResult.channel_label,
            TestResult.scenario,
            TestResult.iteration,
        ).all()

        wb = Workbook()

        self._write_summary_sheet(wb, run, results)
        self._write_worst10_sheet(wb, results)
        self._write_sweep_data_sheet(wb, results, db)

        output = BytesIO()
        wb.save(output)
        return output.getvalue()

    def _write_summary_sheet(self, wb, run, results):
        ws = wb.active
        ws.title = "Summary"

        ws.cell(row=1, column=1, value="Test Run Summary").font = Font(bold=True, size=14)
        ws.cell(row=3, column=1, value="Run ID:").font = Font(bold=True)
        ws.cell(row=3, column=2, value=run.id)
        ws.cell(row=4, column=1, value="Phone:").font = Font(bold=True)
        ws.cell(row=4, column=2, value=f"{run.phone_model or 'N/A'} ({run.phone_serial})")
        ws.cell(row=5, column=1, value="Callbox:").font = Font(bold=True)
        ws.cell(row=5, column=2, value=run.callbox_name)
        ws.cell(row=6, column=1, value="Status:").font = Font(bold=True)
        ws.cell(row=6, column=2, value=run.status)

        headers = [
            "Technology",
            "Band",
            "Channel",
            "Scenario",
            "Iteration",
            "Attach Status",
            "Sensitivity (dBm)",
            "Reference (dBm)",
            "Desense (dB)",
            "Retry",
            "Floor Hit",
            "Failure Reason",
        ]
        row = 8
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=row, column=col, value=h)
            cell.font = self.HEADER_FONT
            cell.fill = self.HEADER_FILL
            cell.border = self.THIN_BORDER
            cell.alignment = Alignment(horizontal="center")

        for r in results:
            row += 1
            ws.cell(row=row, column=1, value=r.technology).border = self.THIN_BORDER
            ws.cell(row=row, column=2, value=r.band).border = self.THIN_BORDER
            ws.cell(row=row, column=3, value=r.channel_label or "M").border = self.THIN_BORDER
            ws.cell(row=row, column=4, value=r.scenario).border = self.THIN_BORDER
            ws.cell(row=row, column=5, value=r.iteration).border = self.THIN_BORDER
            status = r.attach_status or "N/A"
            status_cell = ws.cell(row=row, column=6, value=status)
            status_cell.border = self.THIN_BORDER
            ws.cell(row=row, column=7, value=round(r.sensitivity_dbm, 2)).border = self.THIN_BORDER
            ws.cell(
                row=row,
                column=8,
                value=round(r.reference_sensitivity_dbm, 2) if r.reference_sensitivity_dbm is not None else "N/A",
            ).border = self.THIN_BORDER
            desense_cell = ws.cell(row=row, column=9, value=round(r.desense_db, 2) if r.desense_db is not None else "N/A")
            desense_cell.border = self.THIN_BORDER
            ws.cell(row=row, column=10, value=r.retry_count or 0).border = self.THIN_BORDER
            ws.cell(row=row, column=11, value="Y" if r.floor_hit else "N").border = self.THIN_BORDER
            ws.cell(row=row, column=12, value=r.failure_reason or "").border = self.THIN_BORDER
            if status in ("ATTACH_FAIL", "MEASUREMENT_FAIL"):
                status_cell.fill = self.FAIL_FILL
            if r.desense_db is not None:
                if r.desense_db > -1:
                    desense_cell.fill = self.PASS_FILL
                elif r.desense_db > -3:
                    desense_cell.fill = self.WARN_FILL
                else:
                    desense_cell.fill = self.FAIL_FILL

        for col in range(1, 13):
            ws.column_dimensions[get_column_letter(col)].width = 16

    def _write_worst10_sheet(self, wb, results):
        ws = wb.create_sheet("Worst10")
        headers = [
            "Rank",
            "Run ID",
            "Technology",
            "Band",
            "Channel",
            "Scenario",
            "Desense (dB)",
            "Sensitivity (dBm)",
            "Reference (dBm)",
            "Attach Status",
            "Measured At",
        ]
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.font = self.HEADER_FONT
            cell.fill = self.HEADER_FILL
            cell.border = self.THIN_BORDER
            cell.alignment = Alignment(horizontal="center")

        worst_rows = sorted(
            [r for r in results if (not r.is_reference and r.desense_db is not None)],
            key=lambda x: x.desense_db,
        )[:10]

        row = 1
        for idx, r in enumerate(worst_rows, start=1):
            row += 1
            ws.cell(row=row, column=1, value=idx).border = self.THIN_BORDER
            ws.cell(row=row, column=2, value=str(r.test_run_id)[:8]).border = self.THIN_BORDER
            ws.cell(row=row, column=3, value=r.technology).border = self.THIN_BORDER
            ws.cell(row=row, column=4, value=r.band).border = self.THIN_BORDER
            ws.cell(row=row, column=5, value=r.channel_label or "M").border = self.THIN_BORDER
            ws.cell(row=row, column=6, value=r.scenario).border = self.THIN_BORDER
            desense_cell = ws.cell(row=row, column=7, value=round(r.desense_db, 2))
            desense_cell.border = self.THIN_BORDER
            ws.cell(row=row, column=8, value=round(r.sensitivity_dbm, 2)).border = self.THIN_BORDER
            ws.cell(
                row=row,
                column=9,
                value=round(r.reference_sensitivity_dbm, 2) if r.reference_sensitivity_dbm is not None else "N/A",
            ).border = self.THIN_BORDER
            status_cell = ws.cell(row=row, column=10, value=r.attach_status or "N/A")
            status_cell.border = self.THIN_BORDER
            ws.cell(
                row=row,
                column=11,
                value=r.measured_at.strftime("%Y-%m-%d %H:%M:%S") if r.measured_at else "",
            ).border = self.THIN_BORDER
            if r.desense_db > -1:
                desense_cell.fill = self.PASS_FILL
            elif r.desense_db > -3:
                desense_cell.fill = self.WARN_FILL
            else:
                desense_cell.fill = self.FAIL_FILL
            if (r.attach_status or "") in ("ATTACH_FAIL", "MEASUREMENT_FAIL"):
                status_cell.fill = self.FAIL_FILL

        for col in range(1, 12):
            ws.column_dimensions[get_column_letter(col)].width = 16

    def _write_sweep_data_sheet(self, wb, results, db: Session):
        ws = wb.create_sheet("SweepData")
        row = 1
        for r in results:
            ws.cell(
                row=row,
                column=1,
                value=f"{r.technology} {r.band}-{r.channel_label or 'M'} {r.scenario} iter={r.iteration}",
            ).font = Font(bold=True)
            row += 1
            sweep: list = []
            task = db.query(TaskRecord).filter_by(result_id=r.id).first()
            if task:
                sweep = search_log_to_points(db, int(task.id))
            if not sweep and r.sweep_data_json:
                try:
                    sweep = json.loads(r.sweep_data_json)
                except Exception:
                    sweep = []
            if sweep:
                for col, h in enumerate(
                    ["Power (dBm)", "BLER", "Stage", "TXPWR", "RSRP", "Link Lost"], 1
                ):
                    cell = ws.cell(row=row, column=col, value=h)
                    cell.font = self.HEADER_FONT
                    cell.fill = self.HEADER_FILL
                    cell.border = self.THIN_BORDER
                row += 1
                for pt in sweep:
                    ws.cell(row=row, column=1, value=pt.get("power_dbm")).border = self.THIN_BORDER
                    ws.cell(row=row, column=2, value=pt.get("bler")).border = self.THIN_BORDER
                    ws.cell(row=row, column=3, value=pt.get("stage")).border = self.THIN_BORDER
                    ws.cell(row=row, column=4, value=pt.get("tx_power_dbm")).border = self.THIN_BORDER
                    ws.cell(row=row, column=5, value=pt.get("rsrp_report")).border = self.THIN_BORDER
                    ws.cell(row=row, column=6, value=pt.get("link_lost")).border = self.THIN_BORDER
                    row += 1
            row += 2
        for col in range(1, 7):
            ws.column_dimensions[get_column_letter(col)].width = 16
