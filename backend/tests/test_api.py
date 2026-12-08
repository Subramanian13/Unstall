import os

import httpx
import pytest

from backend.app.core.identity import fixture_id

pytestmark = pytest.mark.integration


def test_api_health_catalog_and_tenant_routes(token):
    slug = "meridian-search"
    other = "copperbyte-staffing"
    local_job = fixture_id(f"{slug}/job/0")
    foreign_job = fixture_id(f"{other}/job/0")
    path = f"/agencies/{slug}/jobs"
    with httpx.Client(base_url=os.getenv("UNSTALL_API_URL", "http://127.0.0.1:8100"), trust_env=False) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/ready").json() == {"status": "ready"}
        assert client.get(path).status_code == 401
        headers = {"Authorization": f"Bearer {token()}"}
        assert len(client.get("/sandbox/agencies", headers=headers).json()) == 3
        foreign = {"Authorization": f"Bearer {token(other)}"}
        assert client.get("/sandbox/agencies", headers=foreign).status_code == 403
        assert client.get(path, headers=foreign).status_code == 404
        assert client.get(f"{path}/{foreign_job}", headers=headers).status_code == 404
        assert client.get(f"{path}/{local_job}", headers=headers).json()["records"][0]["record_id"] == str(local_job)
        assert len(client.get(path, headers=headers, params={"limit": 1}).json()["records"]) == 1
