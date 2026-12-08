import asyncio
import json
import logging
import os
from time import monotonic
from urllib.parse import urlsplit

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp.types import Tool
from pydantic import ValidationError

from backend.app.schemas.evidence import ToolResult

logger = logging.getLogger(__name__)

PORTS = {"recruitment": 8101, "communication": 8102, "calendar": 8103, "knowledge": 8104}


def local_http_client(headers=None, timeout=None, auth=None) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth, trust_env=False)


def server_urls() -> dict[str, str]:
    return {
        name: os.getenv(f"UNSTALL_{name.upper()}_URL", f"http://127.0.0.1:{port}/mcp")
        for name, port in PORTS.items()
    }


class MCPClientError(RuntimeError):
    def __init__(self, server: str, operation: str, reason: str):
        self.reason = reason
        super().__init__(f"{server}/{operation}: {reason}")


class SandboxMCPClient:
    """Bind an already authenticated service credential to its local MCP endpoints."""

    def __init__(self, urls: dict[str, str], token: str, timeout: float = 8):
        connections = {}
        for name, url in urls.items():
            parsed = urlsplit(url)
            if (name not in PORTS or parsed.scheme != "http" or parsed.username is not None
                    or parsed.hostname not in {"127.0.0.1", "localhost", f"{name}-mcp"}
                    or parsed.path != "/mcp" or parsed.query or parsed.fragment):
                raise ValueError("Unexpected sandbox MCP endpoint")
            connections[name] = {
                "transport": "streamable_http", "url": url,
                "headers": {"Authorization": f"Bearer {token}"},
                "httpx_client_factory": local_http_client,
            }
        self.adapter = MultiServerMCPClient(connections)
        self.servers = tuple(connections)
        self.timeout = timeout

    async def _execute(self, server, operation, action):
        started = monotonic()
        outcome = "failed"
        try:
            client_error = None
            async with asyncio.timeout(self.timeout):
                async with self.adapter.session(server) as session:
                    try:
                        result = await action(session)
                    except MCPClientError as error:
                        # Keep application errors out of the transport task group.
                        client_error = error
            if client_error is not None:
                raise client_error
            outcome = result.status if isinstance(result, ToolResult) else "ok"
            return result
        except TimeoutError:
            outcome = "timeout"
            raise MCPClientError(server, operation, outcome) from None
        except MCPClientError as error:
            outcome = error.reason
            raise
        except Exception:
            outcome = "connection_or_protocol_failure"
            raise MCPClientError(server, operation, outcome) from None
        finally:
            logger.info(
                "mcp server=%s operation=%s outcome=%s duration_ms=%d",
                server, operation, outcome, (monotonic() - started) * 1000,
            )

    async def discover(self, server: str) -> list[Tool]:
        async def list_tools(session):
            tools = []
            cursor = None
            seen = set()
            while True:
                response = await session.list_tools(cursor=cursor)
                tools.extend(response.tools)
                cursor = response.nextCursor
                if cursor is None:
                    return tools
                if cursor in seen or len(seen) >= 20:
                    raise MCPClientError(server, "tools/list", "invalid_tool_catalog")
                seen.add(cursor)

        return await self._execute(server, "tools/list", list_tools)

    async def call(self, server: str, tool: str, arguments: dict) -> ToolResult:
        async def invoke(session):
            response = await session.call_tool(tool, arguments)
            if response.isError:
                raise MCPClientError(server, tool, "tool_error")
            try:
                result = ToolResult.model_validate_json(json.dumps(response.structuredContent), strict=True)
                if any(record.source_system != server for record in result.records):
                    raise ValueError("Unexpected evidence source")
                return result
            except (ValidationError, ValueError):
                raise MCPClientError(server, tool, "invalid_response") from None

        return await self._execute(server, tool, invoke)
