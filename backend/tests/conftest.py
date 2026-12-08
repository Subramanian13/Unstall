import json
import os

import pytest

from backend.app.integrations.mcp_client import SandboxMCPClient, server_urls


@pytest.fixture
def token():
    def get(agency="meridian-search", name="reader"):
        for entry in json.loads(os.environ["UNSTALL_CREDENTIALS"]):
            if entry["agency"] == agency and entry["name"] == name:
                return entry["token"]
        raise AssertionError("Missing test credential; initialize the documented sandbox configuration")
    return get


@pytest.fixture
def reader(token):
    return SandboxMCPClient(server_urls(), token())


@pytest.fixture
def operator(token):
    return SandboxMCPClient(server_urls(), token(name="operator"))
