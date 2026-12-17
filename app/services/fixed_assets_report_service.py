"""PDF register of fixed assets: all of them, or those matching the list filters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from fpdf.fonts import FontFace

from app.services.pdf_report_base import (
    HEAD_BG,
    INK,
    MUTED,
    ReportPDF,
    fmt_money,
    utc_now_label,
)


def report_filename(today: date | None = None) -> str:
    return f"fixed-assets-{(today or date.today()).isoformat()}.pdf"


def _rows(assets: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for asset in assets:
        quantity = int(asset["quantity"] or 0)
        unit_value = float(asset["initial_value"] or 0)
        rows.append({
            "name": str(asset["name"]),
            "category": str(asset["category"] or "-"),
            "responsible": str(asset["responsible_person"] or "-"),
            "registered": str(asset["registration_date"] or "-"),
            "quantity": quantity,
            "unit": unit_value,
            "total": unit_value * quantity,
        })
    rows.sort(key=lambda r: (r["category"].casefold(), r["name"].casefold()))
    return rows


def _category_summary(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    by_category: dict[str, dict[str, Any]] = {}
    for r in rows:
        entry = by_category.setdefault(r["category"], {"category": r["category"], "assets": 0, "quantity": 0, "total": 0.0})
        entry["assets"] += 1
        entry["quantity"] += r["quantity"]
        entry["total"] += r["total"]
    return sorted(by_category.values(), key=lambda e: e["category"].casefold())


def build_fixed_assets_report(assets: Sequence[Mapping[str, Any]], filters_text: str = "") -> bytes:
    """``filters_text`` says what ``assets`` was filtered by; empty when it is the whole register."""
    generated = utc_now_label()
    rows = _rows(assets)
    categories = _category_summary(rows)
    sum_qty = sum(r["quantity"] for r in rows)
    sum_value = sum(r["total"] for r in rows)

    pdf = ReportPDF("Fixed assets register", generated)
    pdf.add_page()
    scope = "Filtered fixed assets" if filters_text else "All registered fixed assets"
    subtitle = f"{scope}  ·  as of {generated}"
    if filters_text:
        subtitle += f"\nFilters: {filters_text}"
    pdf.report_heading("Fixed assets report", subtitle)

    pdf.summary_tiles([
        ("Fixed assets", str(len(rows)), INK),
        ("Total quantity", str(sum_qty), INK),
        ("Total value", fmt_money(sum_value), INK),
        ("Categories", str(len(categories)), INK),
    ])

    if not rows:
        pdf.section("Fixed assets")
        pdf.empty_state("No fixed assets match the filters." if filters_text else "No fixed assets are registered.")
        return bytes(pdf.output())

    headings = FontFace(emphasis="BOLD", color=MUTED, fill_color=HEAD_BG)
    total_style = FontFace(emphasis="BOLD", fill_color=HEAD_BG)
    table_opts = dict(
        headings_style=headings,
        borders_layout="HORIZONTAL_LINES",
        line_height=4.8,
        padding=(1.2, 1.5),
    )

    # --- Summary by category ---------------------------------------------------
    pdf.section("Summary by category")
    pdf.table_text_style()
    with pdf.table(
        col_widths=(70, 25, 25, 35, 25),
        text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT"),
        **table_opts,
    ) as table:
        head = table.row()
        for text in ("Category", "Assets", "Quantity", "Total value", "Share of value"):
            head.cell(text)
        for c in categories:
            row = table.row()
            row.cell(c["category"])
            row.cell(str(c["assets"]))
            row.cell(str(c["quantity"]))
            row.cell(fmt_money(c["total"]))
            share = (c["total"] / sum_value * 100) if sum_value else 0.0
            row.cell(f"{share:.1f}%", style=FontFace(color=MUTED))
        total = table.row()
        total.cell("Total", style=total_style, align="LEFT")
        total.cell(str(len(rows)), style=total_style)
        total.cell(str(sum_qty), style=total_style)
        total.cell(fmt_money(sum_value), style=total_style)
        total.cell("100.0%" if sum_value else "-", style=total_style)
    pdf.ln(6)

    # --- Asset register ----------------------------------------------------------
    pdf.section("Asset register")
    # Row numbers of four digits or more need a wider column to stay on one line.
    digits = len(str(len(rows)))
    extra = 2 * (digits - 3) + 0.5 if digits > 3 else 0
    pdf.text_table(
        col_widths=(8 + extra, 40 - extra, 30, 30, 20, 12, 20, 20),
        aligns=("RIGHT", "LEFT", "LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT"),
        headings=("#", "Asset", "Category", "Responsible", "Registered", "Qty", "Unit value", "Total value"),
        rows=(
            (
                str(index), r["name"], r["category"], r["responsible"], r["registered"],
                str(r["quantity"]), fmt_money(r["unit"]), fmt_money(r["total"]),
            )
            for index, r in enumerate(rows, start=1)
        ),
        total={5: str(sum_qty), 7: fmt_money(sum_value)},
        muted_columns=(0,),
    )

    pdf.ln(2)
    pdf.note(
        "Assets are grouped by category and sorted by name. Unit value is the initial value recorded on the "
        "fixed asset. Total value = unit value × quantity."
    )
    return bytes(pdf.output())
