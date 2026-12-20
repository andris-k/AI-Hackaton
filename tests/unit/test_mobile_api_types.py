"""The phone app's API types come from the API description: keep them in step."""

from __future__ import annotations

from scripts import export_openapi


def test_the_mobile_apps_copy_of_the_api_description_is_current() -> None:
    saved = export_openapi.TARGET.read_text(encoding="utf-8")
    assert saved == export_openapi.openapi_text(), (
        "The API changed: run `python -m scripts.export_openapi`, then `npm run api:types` in mobile/."
    )
