"""The blank BOM workbook users download, fill and upload on Generate SLD.

One sheet, "BOM by Board", with only the header row in the layout text_sld.from_excel reads:
Sr No / Board / Section / Item / Specification / Qty / Unit / Feeder / Tag / Remarks, and one example
row in grey italics marked "e.g." in Sr No: the reader skips it (text_sld.EXAMPLE_MARK) if it is left in.
"""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

COLUMNS: list[tuple[str, int]] = [
    ("Sr No", 7), ("Board", 16), ("Section", 13), ("Item", 30), ("Specification", 30),
    ("Qty", 7), ("Unit", 8), ("Feeder / Tag", 22), ("Remarks", 24),
]

GREEN = "217346"
GREY = "8A939B"
EXAMPLE = ["e.g.", "SB.L2.MECH", "Incoming", "Metering CT", "100/5A, CL 0.5, 15VA", 4, "Nos", "Incomer", ""]
FILL_ROWS = 500   # rows the Section dropdown covers


def build() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "BOM by Board"
    ws.append([c for c, _ in COLUMNS])

    edge = Side(style="thin", color="185C37")
    for i, (name, width) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=GREEN)
        cell.alignment = Alignment(vertical="center", horizontal="right" if name in ("Sr No", "Qty") else "left")
        cell.border = Border(bottom=edge, right=edge)
        ws.column_dimensions[cell.column_letter].width = width
    ws.row_dimensions[1].height = 22

    ws.append(EXAMPLE)
    for i, (name, _) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=2, column=i)
        cell.font = Font(italic=True, color=GREY)
        if name in ("Sr No", "Qty"):
            cell.alignment = Alignment(horizontal="right")

    section = DataValidation(type="list", formula1='"Incoming,Outgoing,Others"', allow_blank=True)
    section.add(f"C2:C{FILL_ROWS + 1}")
    ws.add_data_validation(section)

    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
