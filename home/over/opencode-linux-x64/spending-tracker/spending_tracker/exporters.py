"""Formatted Excel workbook with charts and a human-readable review sheet."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import Transaction

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(color="FFFFFF", bold=True)
MONEY_FORMAT = '#,##0.00;[Red]-#,##0.00'


def _header(ws: Any, row: int = 1) -> None:
    for cell in ws[row]:
        if cell.value is not None:
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = ws.cell(row=row + 1, column=1)


def _autosize(ws: Any, max_width: int = 52) -> None:
    for column in ws.columns:
        letter = get_column_letter(column[0].column)
        width = max((len(str(c.value)) for c in column if c.value is not None), default=8)
        ws.column_dimensions[letter].width = min(max(width + 2, 11), max_width)


def _write_rows(ws: Any, headers: list[str], rows: list[list[Any]]) -> None:
    ws.append(headers)
    for row in rows:
        ws.append(row)
    _header(ws)
    _autosize(ws)
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"


def export_excel(
    path: str,
    transactions: list[Transaction],
    monthly: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    recurring: list[dict[str, Any]],
    anomalies: list[dict[str, Any]],
    summary_text: str,
) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    # --- Transactions -------------------------------------------------------
    ws = wb.active
    ws.title = "Transactions"
    rows = [
        [
            tx.date,
            tx.account,
            tx.description,
            tx.amount,
            tx.currency,
            tx.category,
            "Spend" if tx.is_spend else "Income",
            tx.id,
        ]
        for tx in sorted(transactions, key=lambda t: (t.date, t.account), reverse=True)
    ]
    _write_rows(
        ws,
        ["Date", "Account", "Description", "Amount", "Currency", "Category", "Type", "ID"],
        rows,
    )
    for row in ws.iter_rows(min_row=2, min_col=1, max_col=8):
        row[0].number_format = "yyyy-mm-dd"
        row[3].number_format = MONEY_FORMAT
    if rows:
        last = len(rows) + 1
        ws.conditional_formatting.add(
            f"D2:D{last}",
            CellIsRule(operator="greaterThan", formula=["0"], font=Font(color="9C0006")),
        )
        ws.conditional_formatting.add(
            f"D2:D{last}",
            CellIsRule(operator="lessThan", formula=["0"], font=Font(color="006100")),
        )

    # --- Monthly ------------------------------------------------------------
    ws = wb.create_sheet("Monthly")
    cat_names = [f"{c['category']} ({c['currency']})" for c in categories]
    headers = ["Month", "Currency", "Total Spend", "Total Income", "Net", "Transactions"] + cat_names
    rows = [
        [m["month"], m["currency"], m["total_spend"], m["total_income"], m["net"], m["count"]]
        + [m["categories"].get(name, 0) for name in cat_names]
        for m in monthly
    ]
    _write_rows(ws, headers, rows)
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=len(headers)):
        for cell in row:
            cell.number_format = MONEY_FORMAT
    # Charts mix currencies badly; only add them when the roll-up is single-currency.
    if rows and len({r[1] for r in rows}) == 1:
        chart = BarChart()
        chart.type = "col"
        chart.title = f"Monthly spending ({rows[0][1]})"
        chart.y_axis.title = "Amount"
        chart.x_axis.title = "Month"
        data = Reference(ws, min_col=3, min_row=1, max_row=len(rows) + 1)
        cats = Reference(ws, min_col=1, min_row=2, max_row=len(rows) + 1)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.height, chart.width = 9, 20
        ws.add_chart(chart, f"A{len(rows) + 4}")

    # --- Categories ---------------------------------------------------------
    ws = wb.create_sheet("Categories")
    rows = [
        [c["category"], c["currency"], c["total"], c["count"], c["average"]]
        for c in categories
    ]
    _write_rows(ws, ["Category", "Currency", "Total Spend", "Transactions", "Average"], rows)
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=5):
        for cell in row:
            cell.number_format = MONEY_FORMAT
    if rows and len({r[1] for r in rows}) == 1:
        pie = PieChart()
        pie.title = f"Spending by category ({rows[0][1]})"
        data = Reference(ws, min_col=3, min_row=1, max_row=len(rows) + 1)
        cats = Reference(ws, min_col=1, min_row=2, max_row=len(rows) + 1)
        pie.add_data(data, titles_from_data=True)
        pie.set_categories(cats)
        pie.height, pie.width = 9, 15
        ws.add_chart(pie, "G2")

    # --- Recurring ----------------------------------------------------------
    ws = wb.create_sheet("Recurring")
    rows = [
        [
            r["merchant"], r["amount"], r["currency"], r["count"], r["frequency"],
            r["first_seen"], r["last_seen"], r["total"],
        ]
        for r in recurring
    ]
    _write_rows(
        ws,
        ["Merchant", "Amount", "Currency", "Count", "Frequency", "First Seen", "Last Seen", "Total"],
        rows or [["No recurring charges detected"]],
    )
    if rows:
        for row in ws.iter_rows(min_row=2, min_col=2, max_col=8):
            row[0].number_format = MONEY_FORMAT
            row[6].number_format = MONEY_FORMAT

    # --- Anomalies ----------------------------------------------------------
    ws = wb.create_sheet("Anomalies")
    rows = [
        [
            a["date"], a["account"], a["description"], a["amount"],
            a["currency"], a["category"], a["reason"],
        ]
        for a in anomalies
    ]
    _write_rows(
        ws,
        ["Date", "Account", "Description", "Amount", "Currency", "Category", "Reason"],
        rows or [["No anomalies flagged"]],
    )
    if rows:
        for row in ws.iter_rows(min_row=2, min_col=4, max_col=4):
            row[0].number_format = MONEY_FORMAT

    # --- Review -------------------------------------------------------------
    ws = wb.create_sheet("Review")
    ws["A1"] = "Statement review"
    ws["A1"].font = Font(size=14, bold=True, color="1F3864")
    ws["A3"] = summary_text or "AI review was not enabled. Enable it in config.yaml for a written summary."
    ws["A3"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 115
    ws.row_dimensions[3].height = 190

    wb.save(path)
    return path
