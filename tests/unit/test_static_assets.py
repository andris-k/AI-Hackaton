"""The stylesheet address changes exactly when the stylesheet does."""

from __future__ import annotations

import os

from app import static_assets
from app.views import pages


def test_stylesheet_version_follows_the_content(tmp_path, monkeypatch):
    css = tmp_path / "app.css"
    css.write_text("a {}")
    monkeypatch.setattr(static_assets, "_STYLESHEET", css)
    first = static_assets.stylesheet_url()

    os.utime(css, ns=(10**18, 10**18))  # same content, other time: for example a new Docker build
    assert static_assets.stylesheet_url() == first

    css.write_text("b {}")
    os.utime(css, ns=(2 * 10**18, 2 * 10**18))
    assert static_assets.stylesheet_url() != first


def test_pages_use_the_versioned_stylesheet():
    assert static_assets.stylesheet_url() in pages.render_login_page().body.decode()
