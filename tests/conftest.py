"""Shared fixtures."""

from __future__ import annotations

import pytest

from app import tenancy


@pytest.fixture(autouse=True)
def default_tenant():
    """Tests of the data layer work in the default tenant, the file at
    DATABASE_PATH. In the app, logging in chooses the tenant."""
    with tenancy.use(tenancy.Tenant(tenancy.DEFAULT_TENANT_ID, "Main organization")) as tenant:
        yield tenant
