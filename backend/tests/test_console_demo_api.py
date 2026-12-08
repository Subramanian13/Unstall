import pytest
from fastapi.testclient import TestClient

from backend.app.api.auth import get_principal
from backend.app.api.main import app
from backend.app.core.identity import Principal, fixture_id


@pytest.mark.parametrize(("enabled", "scopes", "agency", "expected"), [
    ("0", {"read", "write"}, "copperbyte-staffing", 404),
    ("1", {"read"}, "copperbyte-staffing", 403),
    ("1", {"read", "write"}, "meridian-search", 404),
    ("1", {"read", "write"}, "copperbyte-staffing", 200),
])
def test_demo_scenarios_require_explicit_mode_scope_and_tenant(monkeypatch, enabled, scopes, agency, expected):
    monkeypatch.setenv("UNSTALL_DEMO_SANDBOX", enabled)
    monkeypatch.setitem(app.dependency_overrides, get_principal, lambda: Principal(
        "console-test", fixture_id("copperbyte-staffing"), frozenset(scopes)
    ))
    response = TestClient(app).get(f"/agencies/{agency}/demo/scenarios")
    assert response.status_code == expected
    if expected == 200:
        assert response.json() == {"A": "Client feedback recovery"}


def test_scan_source_failures_retry_then_reach_terminal_state():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from backend.app.execution.monitor import scan_source_failure

    now = datetime.now(UTC)
    row = SimpleNamespace(status="running", data={})
    scan_source_failure(row, now)
    assert row.status == "pending" and row.due_at == now + timedelta(seconds=5)
    scan_source_failure(row, now)
    assert row.status == "pending" and row.due_at == now + timedelta(seconds=10)
    scan_source_failure(row, now)
    assert row.status == "done" and row.data["error"] == "recruitment_sources_unavailable"
