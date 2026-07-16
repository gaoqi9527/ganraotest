# -*- coding: utf-8 -*-
"""EMC-25131 项目总结：N77 拆页 + 全稿统一克制配色。"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE, MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

# 全稿统一色板（深灰 + 白/灰字，无多色强调）
C_BG = RGBColor(0x12, 0x12, 0x14)
C_PANEL = RGBColor(0x1C, 0x1C, 0x20)
C_BORDER = RGBColor(0x3A, 0x3A, 0x42)
C_TITLE = RGBColor(0xEE, 0xEE, 0xF0)
C_BODY = RGBColor(0xC8, 0xC8, 0xCE)
C_MUTED = RGBColor(0x8A, 0x8A, 0x92)
C_DIM = RGBColor(0x5C, 0x5C, 0x64)

EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2705\u274C\u26A0\uFE0F\u2714\u2716]+"
)


def clone_slide(prs: Presentation, src_slide):
    blank = prs.slide_layouts[6]
    dst = prs.slides.add_slide(blank)
    for shape in src_slide.shapes:
        new_el = copy.deepcopy(shape.element)
        dst.shapes._spTree.insert_element_before(new_el, "p:extLst")
    return dst


def _lum(rgb: RGBColor) -> float:
    return (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000


def _sat(rgb: RGBColor) -> int:
    return max(rgb) - min(rgb)


def is_accent(rgb: RGBColor) -> bool:
    return _sat(rgb) >= 35 and max(rgb) > 70


def map_text_color(rgb: RGBColor, bold: bool = False) -> RGBColor:
    if is_accent(rgb):
        return C_TITLE if bold else C_BODY
    lum = _lum(rgb)
    if lum >= 210:
        return C_TITLE
    if lum >= 150:
        return C_BODY
    if lum >= 90:
        return C_MUTED
    return C_DIM


def map_fill_color(rgb: RGBColor) -> RGBColor | None:
    if _sat(rgb) < 30:
        if _lum(rgb) < 40:
            return None
        if _lum(rgb) > 100:
            return C_PANEL
        return C_PANEL
    return C_PANEL


def set_rgb(color_obj, rgb: RGBColor) -> None:
    try:
        color_obj.rgb = rgb
    except AttributeError:
        pass


def strip_emoji(text: str) -> str:
    return EMOJI_RE.sub("", text).strip()


def set_slide_bg(slide, color: RGBColor = C_BG) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def normalize_shape_colors(shape) -> None:
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        return

    try:
        if shape.fill.type is not None and shape.fill.type == 1:
            c = shape.fill.fore_color
            if c.type == 1:
                mapped = map_fill_color(c.rgb)
                if mapped:
                    set_rgb(shape.fill.fore_color, mapped)
    except Exception:
        pass

    try:
        if shape.line.fill.type is not None and shape.line.fill.type == 1:
            lc = shape.line.color
            if lc.type == 1 and is_accent(lc.rgb):
                set_rgb(shape.line.color, C_BORDER)
    except Exception:
        pass

    if shape.has_table:
        for row in shape.table.rows:
            for cell in row.cells:
                normalize_shape_colors_in_cell(cell)

    if not shape.has_text_frame:
        return

    for p in shape.text_frame.paragraphs:
        for run in p.runs:
            run.font.name = "Microsoft YaHei"
            run.text = strip_emoji(run.text)
            try:
                fc = run.font.color
                if fc.type == 1:
                    run.font.color.rgb = map_text_color(fc.rgb, bool(run.font.bold))
                elif fc.type == 2:
                    run.font.color.theme_color = MSO_THEME_COLOR.LIGHT_1
            except Exception:
                run.font.color.rgb = C_BODY


def normalize_shape_colors_in_cell(cell) -> None:
    try:
        tc = cell.fill
        if tc.type == 1 and tc.fore_color.type == 1:
            mapped = map_fill_color(tc.fore_color.rgb)
            if mapped:
                set_rgb(tc.fore_color, mapped)
    except Exception:
        pass
    for p in cell.text_frame.paragraphs:
        for run in p.runs:
            run.font.name = "Microsoft YaHei"
            run.text = strip_emoji(run.text)
            try:
                if run.font.color.type == 1:
                    run.font.color.rgb = map_text_color(run.font.color.rgb, bool(run.font.bold))
            except Exception:
                run.font.color.rgb = C_BODY


def apply_global_theme(prs: Presentation) -> None:
    for slide in prs.slides:
        set_slide_bg(slide)
        for shape in slide.shapes:
            normalize_shape_colors(shape)


def add_rect(slide, left, top, width, height, fill: RGBColor | None = None, line: RGBColor | None = None):
    shape = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.ROUNDED_RECTANGLE, left, top, width, height)
    if fill:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
    else:
        shape.fill.background()
    if line:
        shape.line.color.rgb = line
        shape.line.width = Pt(0.75)
    else:
        shape.line.fill.background()
    return shape


def add_hline(slide, left, top, width):
    return add_rect(slide, left, top, width, Pt(1), line=C_BORDER)


def add_textbox(slide, left, top, width, height, text, size=12, bold=False,
                color=C_BODY, align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = strip_emoji(text)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = "Microsoft YaHei"
    return box


def add_multiline(slide, left, top, width, height, lines, line_spacing=1.12):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    for i, (text, size, bold, color) in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(3)
        p.line_spacing = line_spacing
        run = p.add_run()
        run.text = strip_emoji(text)
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
        run.font.name = "Microsoft YaHei"
    return box


def add_header_bar(slide, title, subtitle="", page_no=""):
    add_textbox(slide, Inches(0.4), Inches(0.18), Inches(8.6), Inches(0.4), title, 15, True, C_TITLE)
    if subtitle:
        add_textbox(slide, Inches(0.4), Inches(0.54), Inches(8.6), Inches(0.22), subtitle, 9, False, C_MUTED)
    if page_no:
        add_textbox(slide, Inches(9.0), Inches(0.22), Inches(0.75), Inches(0.28), page_no, 9, False, C_DIM, PP_ALIGN.RIGHT)
    add_hline(slide, Inches(0.4), Inches(0.82), Inches(9.2))


def add_footer(slide):
    add_hline(slide, Inches(0.4), Inches(5.28), Inches(9.2))
    add_textbox(slide, Inches(0.4), Inches(5.34), Inches(5), Inches(0.2), "专利和机密 · 请勿传阅", 8, False, C_DIM)


def add_section_title(slide, left, top, text):
    add_textbox(slide, left, top, Inches(4.2), Inches(0.26), text, 10, True, C_TITLE)
    add_hline(slide, left, top + Inches(0.28), Inches(1.5))


def build_n77_tech_slide(slide):
    set_slide_bg(slide)
    add_header_bar(slide, "三、EMC复盘问题 — ④ 前摄干扰 N77 PRX",
                   "技术复盘 · 干扰机理 · 实验验证 · 接地敏感性", "10")
    add_footer(slide)

    add_rect(slide, Inches(0.4), Inches(0.92), Inches(4.5), Inches(4.28), C_PANEL, C_BORDER)
    add_section_title(slide, Inches(0.55), Inches(1.02), "问题现象")
    add_multiline(slide, Inches(0.55), Inches(1.36), Inches(4.1), Inches(0.65), [
        ("N77 PRX 退敏 5dB（暗室 TIS Fail）", 12, True, C_TITLE),
        ("前摄工作场景下，N77 接收灵敏度显著恶化", 9, False, C_MUTED),
    ])
    add_section_title(slide, Inches(0.55), Inches(2.02), "干扰源定位")
    add_multiline(slide, Inches(0.55), Inches(2.36), Inches(4.1), Inches(0.95), [
        ("干扰源：前摄 MIPI 高速信号（3.6–3.9 GHz）", 9, True, C_BODY),
        ("实验① 切换 MIPI 速率 → Desense 随之变化", 9, False, C_MUTED),
        ("实验② 频谱仪点测 FPC/BTB → Data 底噪抬升", 9, False, C_MUTED),
    ])
    add_section_title(slide, Inches(0.55), Inches(3.38), "双路径耦合")
    add_multiline(slide, Inches(0.55), Inches(3.72), Inches(4.1), Inches(1.1), [
        ("路径①  空间辐射 → 直接耦合 N77 天线", 9, False, C_BODY),
        ("路径②  支架钢片/屏蔽罩 → 腔体谐振 → 二次辐射", 9, False, C_BODY),
        ("接地敏感性：向左接地（N77 PA 侧）恶化最明显", 9, True, C_TITLE),
        ("接地面积越大 → 与 PA 屏蔽罩耦合越强", 9, False, C_MUTED),
    ])

    add_rect(slide, Inches(5.1), Inches(0.92), Inches(4.5), Inches(2.0), C_PANEL, C_BORDER)
    add_section_title(slide, Inches(5.25), Inches(1.02), "EVT → DVT → PVT 测试数据")
    rows = [
        ("阶段", "铜箔接地", "三角锥", "暗室 TIS"),
        ("EVT", "向下接大屏蔽罩", "Desense <2dB", "满足企标"),
        ("DVT", "向左靠 N77 PA 侧", "临界 PASS", "Fail 差值 4.2dB"),
        ("PVT", "向左 + 两片连通", "Desense 5dB", "Fail 差值 5.3dB"),
    ]
    y0 = Inches(1.38)
    xs = [Inches(5.28), Inches(6.1), Inches(7.25), Inches(8.2)]
    ws = [Inches(0.75), Inches(1.1), Inches(0.9), Inches(1.0)]
    for ri, row in enumerate(rows):
        for ci, (cell, x, w) in enumerate(zip(row, xs, ws)):
            add_textbox(slide, x, y0 + Inches(0.3 * ri), w, Inches(0.26),
                        cell, 8, ri == 0 or ci == 0, C_TITLE if ri == 0 else C_BODY)

    add_rect(slide, Inches(5.1), Inches(3.05), Inches(4.5), Inches(2.15), C_PANEL, C_BORDER)
    add_section_title(slide, Inches(5.25), Inches(3.15), "三角锥 vs 暗室")
    add_multiline(slide, Inches(5.25), Inches(3.5), Inches(4.15), Inches(1.5), [
        ("三角锥：近场 A/B 对比，环境反射大，临界结果易偏乐观", 9, False, C_MUTED),
        ("暗室：远场绝对测量，CTIA/3GPP 标准环境", 9, False, C_MUTED),
        ("DVT 三角锥临界 PASS ≠ 暗室 Pass", 9, True, C_TITLE),
        ("结论：三角锥看趋势，暗室看绝对值；临界须暗室复测", 9, False, C_BODY),
    ])

    add_hline(slide, Inches(0.4), Inches(4.92), Inches(9.2))
    add_textbox(slide, Inches(0.4), Inches(4.98), Inches(9.2), Inches(0.42),
                "主措施：MIPI 速率切换（零成本）｜设计规则：射频 PA 屏蔽罩不作为前摄接地参考｜遗留：仿真验证铜箔接地面积/方向",
                9, False, C_MUTED, PP_ALIGN.CENTER)


def build_n77_process_slide(slide):
    set_slide_bg(slide)
    add_header_bar(slide, "三、EMC复盘问题 — ④ 前摄干扰 N77 PRX",
                   "流程复盘 · 变更时间线 · 根因分析 · 改进措施", "11")
    add_footer(slide)

    add_rect(slide, Inches(0.4), Inches(0.92), Inches(9.2), Inches(1.45), C_PANEL, C_BORDER)
    add_section_title(slide, Inches(0.55), Inches(1.02), "变更时间线")
    stages = [
        ("EVT", "向下接地 / 基准 OK"),
        ("DVT", "向左接地 / 三角锥临界"),
        ("暗室回测", "TIS Fail / 4.2dB"),
        ("PVT", "两片连通 / 面积加大"),
        ("结果", "Desense 5dB / 未拦截"),
    ]
    x0, step = Inches(0.55), Inches(1.78)
    for i, (name, desc) in enumerate(stages):
        x = x0 + step * i
        add_rect(slide, x, Inches(1.42), Inches(1.55), Inches(0.82), fill=None, line=C_BORDER)
        add_textbox(slide, x + Inches(0.1), Inches(1.48), Inches(1.35), Inches(0.28), name, 10, True, C_TITLE)
        add_textbox(slide, x + Inches(0.1), Inches(1.78), Inches(1.35), Inches(0.4), desc, 8, False, C_MUTED)
        if i < len(stages) - 1:
            add_textbox(slide, x + Inches(1.58), Inches(1.68), Inches(0.18), Inches(0.25), "→", 11, False, C_DIM, PP_ALIGN.CENTER)

    add_rect(slide, Inches(0.4), Inches(2.52), Inches(4.5), Inches(2.68), C_PANEL, C_BORDER)
    add_section_title(slide, Inches(0.55), Inches(2.62), "关键发现")
    add_multiline(slide, Inches(0.55), Inches(2.96), Inches(4.1), Inches(2.05), [
        ("① DVT 三角锥「临界 PASS」是假阳性，暗室回测 TIS 已 Fail", 9, True, C_BODY),
        ("   问题在 DVT 阶段就已种下", 9, False, C_MUTED),
        ("② 假阳性导致 PVT 在错误方向加码（两片铜箔连通）", 9, True, C_BODY),
        ("③ 变更审批无「临界 → 暗室复测」强制升级机制", 9, True, C_BODY),
        ("④ PVT 判断影响小未实测，认知与管控均有缺失", 9, True, C_BODY),
    ])

    add_rect(slide, Inches(5.1), Inches(2.52), Inches(4.5), Inches(2.68), C_PANEL, C_BORDER)
    add_section_title(slide, Inches(5.25), Inches(2.62), "流程改进措施")
    add_multiline(slide, Inches(5.25), Inches(2.96), Inches(4.15), Inches(2.05), [
        ("测试规则", 9, True, C_TITLE),
        ("  · 三角锥须选最大功率角度，与暗室 EIS 对齐", 9, False, C_BODY),
        ("  · 三角锥临界 → 强制暗室复测，不得直接放行", 9, False, C_BODY),
        ("变更管控", 9, True, C_TITLE),
        ("  · PVT 不允许大变更；小变更也必须实测", 9, False, C_BODY),
        ("  · 结构/接地类变更须做整改变更验证", 9, False, C_BODY),
        ("能力建设", 9, True, C_TITLE),
        ("  · 宣导测试规则；建立 EMC 经验库", 9, False, C_BODY),
        ("  · 无样机变更须电磁仿真评估耦合风险", 9, False, C_BODY),
    ])

    add_hline(slide, Inches(0.4), Inches(5.02), Inches(9.2))
    add_textbox(slide, Inches(0.4), Inches(5.08), Inches(9.2), Inches(0.35),
                "根因链：三角锥临界假阳性 → 无暗室升级机制 → 错误接地方向被放行 → PVT 加码恶化",
                9, False, C_MUTED, PP_ALIGN.CENTER)


def patch_toc_text(slide) -> None:
    for shape in slide.shapes:
        if not shape.has_text_frame:
            continue
        for p in shape.text_frame.paragraphs:
            for run in p.runs:
                if "三、25131项目EMC问题分析" in run.text and "N77" not in run.text:
                    run.text = run.text.replace(
                        "三、25131项目EMC问题分析",
                        "三、25131项目EMC问题分析（N77 技术/流程复盘）",
                    )


def main():
    src = Path(r"E:\项目\25131\EMC-25131 项目总结v2.0 -0623.pptx")
    if not src.exists():
        src = Path(r"C:\Users\james.wang\EMCTestTool\temp_emc_ppt.pptx")
    out = src.parent / "EMC-25131 项目总结v2.2 -0706.pptx"

    src_prs = Presentation(str(src))
    dst = Presentation()
    dst.slide_width = src_prs.slide_width
    dst.slide_height = src_prs.slide_height

    for idx in range(9):
        clone_slide(dst, src_prs.slides[idx])

    blank = dst.slide_layouts[6]
    build_n77_tech_slide(dst.slides.add_slide(blank))
    build_n77_process_slide(dst.slides.add_slide(blank))

    for idx in range(11, len(src_prs.slides)):
        clone_slide(dst, src_prs.slides[idx])

    # 全稿统一降饱和：背景、形状填充、文字、去 emoji
    apply_global_theme(dst)
    patch_toc_text(dst.slides[1])

    assert len(dst.slides) == 14
    dst.save(str(out))
    print(f"Saved: {out} ({len(dst.slides)} slides)")


if __name__ == "__main__":
    main()
