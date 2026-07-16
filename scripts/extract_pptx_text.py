# -*- coding: utf-8 -*-
"""提取 PPTX 文本内容"""
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
import sys

def extract(path):
    prs = Presentation(path)
    print(f"FILE: {path}")
    print(f"Slides: {len(prs.slides)}")
    for i, slide in enumerate(prs.slides):
        print(f"\n=== Slide {i+1} ===")
        for shape in slide.shapes:
            if shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    print(f"  [{shape.name}]")
                    for line in text.split("\n"):
                        print(f"    {line}")
            elif shape.shape_type == MSO_SHAPE_TYPE.TABLE:
                tbl = shape.table
                for r in range(len(tbl.rows)):
                    row = [tbl.cell(r, c).text.strip() for c in range(len(tbl.columns))]
                    print("    | " + " | ".join(row))

if __name__ == "__main__":
    out = sys.argv[-1] if len(sys.argv) > 2 and sys.argv[-1].endswith(".txt") else None
    paths = sys.argv[1:-1] if out else sys.argv[1:]
    import io
    sink = open(out, "w", encoding="utf-8") if out else io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    old_print = print
    def p(*a, **k):
        k.setdefault("file", sink)
        old_print(*a, **k)
    import builtins
    builtins.print = p
    for path in paths:
        extract(path)
    if out:
        sink.close()
