"""BOM -> Excel workbook (by section + consolidated)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from bom_engine import BomLine
from schema import SLD

NOTE = "Auto-generated preliminary BOM. Verify with a design engineer."
SECTION_COLS = ["Sr No", "Section ID", "Section Name", "Category", "Item", "Specification", "Tags",
                "Qty", "Unit", "Make", "Unit Price", "Amount"]
CONSOL_COLS = ["Sr No", "Category", "Item", "Specification", "Qty", "Unit", "Used in Sections",
               "Make", "Unit Price", "Amount"]
CATEGORY_ORDER = ["Main Device", "Metering", "Accessory", "Busbar", "Testing", "Enclosure"]


def _cat_rank(category: str) -> int:
    """Known categories in order; any new one goes last instead of crashing the export."""
    return CATEGORY_ORDER.index(category) if category in CATEGORY_ORDER else len(CATEGORY_ORDER)

BOLD = Font(bold=True)
HEAD_FILL = PatternFill("solid", fgColor="1E2328")
HEAD_FONT = Font(bold=True, color="FFFFFF")
GROUP_FILL = PatternFill("solid", fgColor="E4E4DE")
TOTAL_FILL = PatternFill("solid", fgColor="F3E2B3")
MAX_COL_WIDTH = 60
NOTE_ROW, TITLE_ROW, HEADER_ROW = 1, 2, 4


def _header(ws: Worksheet, cols: list[str], sld: SLD) -> None:
    ws.cell(NOTE_ROW, 1, NOTE).font = Font(bold=True, italic=True, color="C8102E")
    ws.cell(TITLE_ROW, 1, f"{sld.project.name}  |  {sld.project.drawing_no}  |  {sld.project.date}").font = BOLD
    for i, c in enumerate(cols, 1):
        cell = ws.cell(HEADER_ROW, i, c)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = ws.cell(HEADER_ROW + 1, 1)


def _autowidth(ws: Worksheet) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows(min_row=HEADER_ROW):
        for cell in row:
            if cell.value is not None and not str(cell.value).startswith("="):
                widths[cell.column] = max(widths.get(cell.column, 0), len(str(cell.value)))
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = min(MAX_COL_WIDTH, w + 3)


def _by_section(ws: Worksheet, sld: SLD, lines: list[BomLine]) -> None:
    _header(ws, SECTION_COLS, sld)
    q, p, a = (SECTION_COLS.index(c) + 1 for c in ("Qty", "Unit Price", "Amount"))
    ql, pl, al = (get_column_letter(x) for x in (q, p, a))
    row, sr, subtotal_cells = HEADER_ROW + 1, 1, []
    order: list[str] = list(dict.fromkeys(ln.section_id for ln in lines))
    for sid in order:
        group = [ln for ln in lines if ln.section_id == sid]
        group.sort(key=lambda ln: _cat_rank(ln.category))
        ws.cell(row, 1, f"{sid} – {group[0].section_name}").font = BOLD
        for c in range(1, len(SECTION_COLS) + 1):
            ws.cell(row, c).fill = GROUP_FILL
        row += 1
        first = row
        for ln in group:
            vals = [sr, ln.section_id, ln.section_name, ln.category, ln.item, ln.spec, ", ".join(ln.tags),
                    ln.qty, ln.unit, "", None, f"={ql}{row}*{pl}{row}"]
            for c, v in enumerate(vals, 1):
                ws.cell(row, c, v)
            sr += 1
            row += 1
        ws.cell(row, a - 1, "Subtotal").font = BOLD
        ws.cell(row, a, f"=SUM({al}{first}:{al}{row - 1})").font = BOLD
        subtotal_cells.append(f"{al}{row}")
        row += 2
    ws.cell(row, a - 1, "Grand total").font = BOLD
    gt = ws.cell(row, a, "=" + "+".join(subtotal_cells) if subtotal_cells else 0)
    gt.font = BOLD
    for c in range(1, len(SECTION_COLS) + 1):
        ws.cell(row, c).fill = TOTAL_FILL
    _autowidth(ws)


def consolidate(lines: list[BomLine]) -> pd.DataFrame:
    """Merge identical items across sections."""
    df = pd.DataFrame([ln.to_dict() for ln in lines])
    if df.empty:
        return pd.DataFrame(columns=["category", "item", "spec", "unit", "qty", "sections"])
    g = (df.groupby(["category", "item", "spec", "unit"], sort=False)
           .agg(qty=("qty", "sum"), sections=("section_id", lambda s: ", ".join(dict.fromkeys(s))))
           .reset_index())
    g["_c"] = g["category"].map(_cat_rank)
    return g.sort_values(["_c"], kind="stable").drop(columns="_c")


def _consolidated(ws: Worksheet, sld: SLD, lines: list[BomLine]) -> None:
    _header(ws, CONSOL_COLS, sld)
    q, p, a = (CONSOL_COLS.index(c) + 1 for c in ("Qty", "Unit Price", "Amount"))
    ql, pl, al = (get_column_letter(x) for x in (q, p, a))
    row = HEADER_ROW + 1
    for sr, r in enumerate(consolidate(lines).itertuples(index=False), 1):
        vals = [sr, r.category, r.item, r.spec, float(r.qty), r.unit, r.sections, "", None, f"={ql}{row}*{pl}{row}"]
        for c, v in enumerate(vals, 1):
            ws.cell(row, c, v)
        row += 1
    ws.cell(row + 1, a - 1, "Grand total").font = BOLD
    ws.cell(row + 1, a, f"=SUM({al}{HEADER_ROW + 1}:{al}{row - 1})").font = BOLD
    for c in range(1, len(CONSOL_COLS) + 1):
        ws.cell(row + 1, c).fill = TOTAL_FILL
    _autowidth(ws)


def export_bom(sld: SLD, lines: list[BomLine], out_path: Path) -> Path:
    """Write the two-sheet BOM workbook and return its path."""
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "BOM by Section"
    _by_section(ws1, sld, lines)
    _consolidated(wb.create_sheet("Consolidated BOM"), sld, lines)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path
