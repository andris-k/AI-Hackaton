"""Addresses of the app's own static files."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

_STYLESHEET = Path(__file__).resolve().parent / "static" / "app.css"


@lru_cache(maxsize=1)
def _content_hash(path: Path, modified_ns: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def stylesheet_url() -> str:
    """The stylesheet with a version taken from its content, so browsers fetch
    it again exactly when it has changed. Read again only when the file changes."""
    return f"/static/app.css?v={_content_hash(_STYLESHEET, _STYLESHEET.stat().st_mtime_ns)}"
