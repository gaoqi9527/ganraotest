"""报告导出：CSV + HTML。"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from ..models import RunReport, StepVerdict


def export_report(report: RunReport, output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = report.started_at.strftime("%Y%m%d_%H%M%S")
    csv_path = output_dir / f"desense_{stamp}.csv"
    html_path = output_dir / f"desense_{stamp}.html"

    _write_csv(report, csv_path)
    _write_html(report, html_path)
    return csv_path, html_path


def _write_csv(report: RunReport, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([
            "step", "module_id", "baseline_db", "interference_db",
            "delta_db", "limit_db", "verdict", "message",
        ])
        if report.baseline:
            writer.writerow([
                report.baseline.label,
                report.baseline.module_id,
                f"{report.baseline.value_db:.3f}",
                "",
                "",
                "",
                "BASELINE",
                "",
            ])
        for row in report.step_results:
            writer.writerow([
                row.step_name,
                row.module_id,
                f"{row.baseline_value_db:.3f}",
                f"{row.interference_value_db:.3f}",
                f"{row.delta_db:+.3f}",
                "" if row.limit_db is None else f"{row.limit_db:.3f}",
                row.verdict.value,
                row.message,
            ])
        writer.writerow([])
        writer.writerow(["overall_verdict", report.overall_verdict.value])


def _write_html(report: RunReport, path: Path) -> None:
    finished = report.finished_at or datetime.now()
    duration = (finished - report.started_at).total_seconds()
    verdict_colors = {
        StepVerdict.PASS: "#2d6a4f",
        StepVerdict.FAIL: "#c1121f",
        StepVerdict.ERROR: "#6a040f",
        StepVerdict.SKIP: "#6c757d",
    }
    overall_color = verdict_colors.get(report.overall_verdict, "#333")

    rows_html = ""
    if report.baseline:
        rows_html += (
            f"<tr><td>{report.baseline.label}</td><td>-</td>"
            f"<td colspan='2'>{report.baseline.value_db:.2f} dBm</td>"
            f"<td>BASELINE</td><td></td></tr>\n"
        )
    for row in report.step_results:
        color = verdict_colors.get(row.verdict, "#333")
        rows_html += (
            f"<tr>"
            f"<td>{row.step_name}</td>"
            f"<td><code>{row.module_id}</code></td>"
            f"<td>{row.baseline_value_db:.2f}</td>"
            f"<td>{row.interference_value_db:.2f}</td>"
            f"<td>{row.delta_db:+.2f}</td>"
            f"<td style='color:{color};font-weight:600'>{row.verdict.value}</td>"
            f"<td>{row.message}</td>"
            f"</tr>\n"
        )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>Desense 报告 · {report.plan_name}</title>
  <style>
    body {{ font-family: "Microsoft YaHei", sans-serif; margin: 32px; color: #1a1a2e; }}
    h1 {{ font-size: 22px; }}
    .meta {{ color: #5c6778; margin-bottom: 24px; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
    th, td {{ border: 1px solid #dee2e6; padding: 10px 12px; text-align: left; }}
    th {{ background: #0d1b2a; color: #fff; }}
    tr:nth-child(even) {{ background: #f8f9fa; }}
    .verdict {{ font-size: 18px; font-weight: 700; color: {overall_color}; }}
  </style>
</head>
<body>
  <h1>Desense 测试报告</h1>
  <div class="meta">
    <div>计划：{report.plan_name}</div>
    <div>设备：{report.device_serial or "（未指定）"}</div>
    <div>开始：{report.started_at.strftime("%Y-%m-%d %H:%M:%S")}</div>
    <div>耗时：{duration:.0f} 秒</div>
    <div class="verdict">总判定：{report.overall_verdict.value}</div>
  </div>
  <table>
    <thead>
      <tr>
        <th>场景</th><th>模块 ID</th><th>基准 (dBm)</th><th>干扰态 (dBm)</th>
        <th>Δ (dB)</th><th>判定</th><th>说明</th>
      </tr>
    </thead>
    <tbody>
{rows_html}
    </tbody>
  </table>
</body>
</html>
"""
    path.write_text(html, encoding="utf-8")
