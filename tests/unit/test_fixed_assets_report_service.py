from datetime import date

import pytest

from app.services import fixed_assets_report_service as svc
from app.services.pdf_report_base import ReportPDF


def _asset(name: str, category: str, quantity: int, value: float) -> dict:
    return {
        "name": name,
        "category": category,
        "quantity": quantity,
        "initial_value": value,
        "responsible_person": "Anna",
        "registration_date": "2026-01-01",
    }


def test_report_filename_uses_date() -> None:
    assert svc.report_filename(date(2026, 11, 15)) == "fixed-assets-2026-11-15.pdf"


def test_rows_sorted_by_category_then_name_with_line_totals() -> None:
    rows = svc._rows([
        _asset("Desk", "Furniture", 2, 100.0),
        _asset("laptop", "IT", 3, 50.0),
        _asset("Chair", "furniture", 1, 10.0),
    ])
    assert [r["name"] for r in rows] == ["Chair", "Desk", "laptop"]
    assert rows[1]["total"] == 200.0


def test_category_summary_aggregates() -> None:
    rows = svc._rows([_asset("A", "IT", 2, 10.0), _asset("B", "IT", 1, 5.0), _asset("C", "Furniture", 4, 1.0)])
    summary = {c["category"]: c for c in svc._category_summary(rows)}
    assert summary["IT"] == {"category": "IT", "assets": 2, "quantity": 3, "total": 25.0}
    assert summary["Furniture"]["total"] == 4.0


def test_build_report_returns_pdf_bytes() -> None:
    assert svc.build_fixed_assets_report([_asset("A", "IT", 1, 1.0)]).startswith(b"%PDF")
    assert svc.build_fixed_assets_report([]).startswith(b"%PDF")


@pytest.mark.parametrize("text", [
    "Desk",
    "Height-adjustable desk walnut #9931",
    "Double  spaces   and a trailing space ",
    "Averyveryverylongwordthatdoesnotfitinonecolumn end",
    "Short Averyveryverylongwordthatdoesnotfitinonecolumn",
    "Jānis Bērziņš Škoda Kärcher",
    "Tab\tand no\u00a0break and soft\u00adhyphenated words",
    "Two\nlines",
])
def test_table_wraps_text_like_fpdf(text: str) -> None:
    pdf = ReportPDF("Test", "now")
    pdf.add_page()
    pdf.table_text_style()
    for width in (8.0, 20.0, 37.0):
        expected = pdf.multi_cell(width + 2 * pdf.c_margin, text=text, align="L", dry_run=True, output="LINES")
        assert pdf._wrap(text, width, pdf.get_string_width) == expected


def test_long_report_repeats_headings_on_every_page(monkeypatch) -> None:
    drawn: list[tuple[int, str]] = []
    original = ReportPDF.text

    def text(self, x, y, text=""):
        drawn.append((self.page_no(), text))
        original(self, x, y, text)

    monkeypatch.setattr(ReportPDF, "text", text)
    svc.build_fixed_assets_report([_asset(f"Asset{i}", "IT", 1, 1.0) for i in range(1000)])

    pages = {page for page, _ in drawn}
    assert len(pages) > 3
    assert [page for page, value in drawn if value == "Responsible"] == sorted(pages)
    assert sum(value.startswith("Asset") and value != "Asset" for _, value in drawn) == 1000
    assert "1000" in [value for _, value in drawn[:-3]]  # the last row number is not wrapped
    assert drawn[-3:] == [(max(pages), "Total"), (max(pages), "1000"), (max(pages), "1 000.00")]
