"""Excel export using openpyxl."""

import csv
import json
from io import BytesIO, StringIO
from sqlalchemy.orm import Session
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from app.models import TestRun, TestResult, TaskRecord, SearchLog
from app.services.task_persistence import search_log_to_points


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

    def export_search_log_csv(self, db: Session, run_id: str) -> str:
        """导出一次 TestRun 下全部探底原始点（CSV）。"""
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
        writer.writerow(
            [
                "test_run_id",
                "task_id",
                "iteration",
                "band",
                "dl_channel",
                "scenario",
                "seq",
                "power_dbm",
                "bler",
                "stage",
                "tx_power_dbm",
                "rsrp_report",
                "callstatic",
                "link_lost",
                "measured_at",
            ]
        )
        for task in tasks:
            rows = (
                db.query(SearchLog)
                .filter_by(task_record_id=task.id)
                .order_by(SearchLog.seq)
                .all()
            )
            for r in rows:
                writer.writerow(
                    [
                        run_id,
                        task.id,
                        task.iteration,
                        task.band,
                        task.dl_channel,
                        task.scenario,
                        r.seq,
                        r.power_dbm,
                        r.bler,
                        r.stage or "",
                        r.tx_power_dbm if r.tx_power_dbm is not None else "",
                        r.rsrp_report if r.rsrp_report is not None else "",
                        r.callstatic if r.callstatic is not None else "",
                        "Y" if r.link_lost else "N",
                        r.measured_at.isoformat() if r.measured_at else "",
                    ]
                )
        return buf.getvalue()

    def export_task_search_log_csv(self, db: Session, task_id: int) -> str:
        """导出单个 Task 的探底点 CSV。"""
        task = db.query(TaskRecord).filter_by(id=task_id).first()
        if not task:
            raise ValueError("Task not found")
        points = search_log_to_points(db, task_id)
        buf = StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "seq",
                "power_dbm",
                "bler",
                "stage",
                "tx_power_dbm",
                "rsrp_report",
                "callstatic",
                "link_lost",
                "link_abort_reason",
            ]
        )
        for i, pt in enumerate(points, start=1):
            writer.writerow(
                [
                    i,
                    pt.get("power_dbm"),
                    pt.get("bler"),
                    pt.get("stage") or "",
                    pt.get("tx_power_dbm", ""),
                    pt.get("rsrp_report", ""),
                    pt.get("callstatic", ""),
                    "Y" if pt.get("link_lost") else "N",
                    pt.get("link_abort_reason") or "",
                ]
            )
        return buf.getvalue()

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
