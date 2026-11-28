"""The /healthz endpoint used by the Docker health check."""

from __future__ import annotations

import json

from app import main


def test_healthz_reports_ok_when_the_database_answers(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))

    response = main.healthz()

    assert response.status_code == 200
    assert json.loads(response.body) == {"status": "ok"}


def test_healthz_reports_an_error_when_the_database_fails(monkeypatch):
    def broken():
        raise OSError("disk gone")

    monkeypatch.setattr(main, "db_session", broken)

    response = main.healthz()

    assert response.status_code == 503
    assert json.loads(response.body) == {"status": "error"}
