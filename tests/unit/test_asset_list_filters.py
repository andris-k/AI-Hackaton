"""Filter bar of the asset list: chips, links that keep the filters, PDF report."""

from __future__ import annotations

from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app import db
from app.routers import fixed_assets as router
from app.services.fixed_assets_service import build_filters, describe_filters
from app.views import pages
from tests.helpers import person_id


@pytest.fixture(autouse=True)
def temp_database(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    db.initialize_database()
    for category in ("IT", "Tools, small", "Vehicles"):
        category_id = str(db.create_fixed_asset_category(category)["id"])
        db.create_fixed_asset(
            name=f"{category} asset",
            category_id=category_id,
            quantity=1,
            initial_value=10.0,
            responsible_person_id=person_id("Jane"),
            registration_date="2026-01-01",
        )


def _render(filters: dict, total: int = 2, page_size: int = 1) -> str:
    response = pages.render_fixed_assets_page(
        "admin@example.com",
        db.list_fixed_assets(1, page_size, filters),
        page=1,
        page_size=page_size,
        total_assets=total,
        filters=filters,
    )
    return unescape(response.body.decode())


def test_describe_filters_removes_one_value_at_a_time() -> None:
    filters = build_filters(
        category=["IT", "Vehicles"], location=["(none)"], initial_value_from="5", initial_value_to="20",
        registration_date_to="2026-02-01",
    )
    entries = describe_filters(filters)
    assert [(e["label"], e["value"]) for e in entries] == [
        ("Category", "IT"),
        ("Category", "Vehicles"),
        ("Location", "No location"),
        ("Value", "5 – 20"),
        ("Registered", "up to 2026-02-01"),
    ]
    assert entries[0]["without"]["category_values"] == ["Vehicles"]
    assert entries[3]["without"]["initial_value_from"] == entries[3]["without"]["initial_value_to"] == ""
    assert describe_filters(build_filters()) == []


def test_links_keep_several_categories_and_names_with_commas() -> None:
    filters = build_filters(category=["IT", "Tools, small"])
    href = pages._assets_list_href(filters, 1, 2)
    categories = parse_qs(urlsplit(href).query)["category"]
    assert categories == ["IT", "Tools, small"]
    assert db.count_fixed_assets(build_filters(category=categories)) == 2
    assert href in _render(filters)


def test_page_shows_chips_and_count_only_when_filtered() -> None:
    filtered = _render(build_filters(category=["IT"]), total=1)
    assert "1 of 3 assets" in filtered
    assert "Remove filter Category: IT" in filtered
    assert "/fixed-assets/report.pdf?category=IT" in filtered

    unfiltered = _render(build_filters(), total=3)
    assert "3 assets" in unfiltered
    assert 'class="filter-chip"' not in unfiltered


def test_pdf_report_uses_the_list_filters(monkeypatch) -> None:
    seen = {}

    def build(assets, filters_text):
        seen.update(names=[a["name"] for a in assets], text=filters_text)
        return b"%PDF"

    monkeypatch.setattr(router.auth_service, "current_user", lambda token: {"email": "admin@example.com"})
    monkeypatch.setattr(router.assets_report_svc, "build_fixed_assets_report", build)
    monkeypatch.setattr(router, "audit", lambda *args, **kwargs: None)
    no_filters = dict.fromkeys((
        "name", "initial_value_from", "initial_value_to", "responsible_person",
        "registration_date_from", "registration_date_to",
    ), "")

    router.fixed_assets_pdf_report(None, **no_filters, category=["IT"], location=[])
    assert seen == {"names": ["IT asset"], "text": "Category: IT"}

    router.fixed_assets_pdf_report(None, **no_filters, category=[], location=[])
    assert len(seen["names"]) == 3
    assert seen["text"] == ""
