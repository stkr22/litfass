"""A signed-in client of the admin API."""

from collections.abc import AsyncIterator

import httpx
import pytest

from litfass.admin.app import create_admin_app
from litfass.admin.settings import AdminSettings
from litfass.db import Pool


@pytest.fixture
async def api(pool: Pool) -> AsyncIterator[httpx.AsyncClient]:
    settings = AdminSettings(database_url="postgresql://unused", dev_auth=True)
    app = create_admin_app(settings, pool)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8080") as c:
        assert (await c.get("/auth/dev-login", follow_redirects=False)).status_code == 307
        yield c
