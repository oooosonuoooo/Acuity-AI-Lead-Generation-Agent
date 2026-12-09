"""Reopen and validate every generated Excel workbook before delivery."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import openpyxl

from app.reports.excel_export import PHONE_HEADER_KEYWORDS, RESTAURANT_MASTER_HEADERS, SHEET_NAMES


@dataclass
class WorkbookValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    lead_count: int = 0
    sheet_count: int = 0


def validate_workbook(
    workbook_path: Path, expected_lead_count: int | None = None
) -> WorkbookValidationResult:
    """Reopen a generated `.xlsx` workbook and verify structure, types, IDs, charts, and safety."""
    errors: list[str] = []
    if not workbook_path.exists() or workbook_path.stat().st_size == 0:
        return WorkbookValidationResult(valid=False, errors=[f"Workbook missing or empty: {workbook_path}"])

    try:
        wb = openpyxl.load_workbook(str(workbook_path), data_only=False)
    except Exception as exc:
        return WorkbookValidationResult(valid=False, errors=[f"Failed to reopen workbook: {exc}"])

    if wb.sheetnames != SHEET_NAMES:
        errors.append(f"Sheet names mismatch: expected {SHEET_NAMES}, got {wb.sheetnames}")

    ws_dash = wb["DAILY DASHBOARD"] if "DAILY DASHBOARD" in wb.sheetnames else None
    if ws_dash is None or len(getattr(ws_dash, "_charts", [])) < 2:
        errors.append("DAILY DASHBOARD missing expected embedded charts")

    lead_count = 0
    if "RESTAURANT MASTER" in wb.sheetnames:
        ws_master = wb["RESTAURANT MASTER"]
        actual_headers = [ws_master.cell(row=1, column=i + 1).value for i in range(len(RESTAURANT_MASTER_HEADERS))]
        if actual_headers != RESTAURANT_MASTER_HEADERS:
            errors.append("RESTAURANT MASTER column headers mismatch")

        lead_ids: set[str] = set()
        phone_cols = [
            i + 1
            for i, h in enumerate(RESTAURANT_MASTER_HEADERS)
            if any(k in h.lower() for k in PHONE_HEADER_KEYWORDS)
        ]

        for r_idx in range(2, ws_master.max_row + 1):
            lid = ws_master.cell(row=r_idx, column=1).value
            if lid is None:
                continue
            lead_count += 1
            lid_str = str(lid)
            if lid_str in lead_ids:
                errors.append(f"Duplicate Lead ID '{lid_str}' in RESTAURANT MASTER")
            lead_ids.add(lid_str)

            for p_col in phone_cols:
                p_cell = ws_master.cell(row=r_idx, column=p_col)
                if p_cell.value not in (None, ""):
                    if p_cell.data_type != "s" or p_cell.number_format != "@":
                        errors.append(f"Phone cell ({r_idx},{p_col}) not stored strictly as text")

    if expected_lead_count is not None and lead_count != expected_lead_count:
        errors.append(f"Lead count mismatch: expected {expected_lead_count}, found {lead_count}")

    # Verify zero unescaped Excel formula strings across all sheets
    for sname in wb.sheetnames:
        ws = wb[sname]
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.lstrip(" ").startswith("="):
                    errors.append(f"Unescaped formula detected in {sname}!{cell.coordinate}")

    return WorkbookValidationResult(
        valid=(len(errors) == 0),
        errors=errors,
        lead_count=lead_count,
        sheet_count=len(wb.sheetnames),
    )
