#!/usr/bin/env python3
"""Unit tests for scripts/infra_rag_mcp_bridge.py."""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from infra_rag_mcp_bridge import load_config, parse_env_file, run_bridge, validate_url


class _MockMcpHandler(BaseHTTPRequestHandler):
    expected_token = "test-secret-token-value"
    received_auth: list[str] = []

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        auth = self.headers.get("Authorization", "")
        self.received_auth.append(auth)
        if auth != f"Bearer {self.expected_token}":
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"Unauthorized"}')
            return

        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        method = body.get("method")
        req_id = body.get("id")

        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "1999-01-01",
                    "serverInfo": {"name": "infra-rag-mcp", "version": "1.0.0"},
                },
            }
        elif method == "tools/list":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": [{"name": "search_home_infra_knowledge"}]},
            }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": "Method not found"},
            }

        encoded = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class InfraRagMcpBridgeTest(unittest.TestCase):
    def test_rejects_open_env_file_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "infra-rag-mcp.env"
            env_path.write_text("RAG_MCP_TOKEN=abc123\n", encoding="utf-8")
            os.chmod(env_path, 0o644)
            with self.assertRaises(PermissionError):
                parse_env_file(env_path)

    def test_loads_0600_env_file_and_strips_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "infra-rag-mcp.env"
            env_path.write_text(
                '# comment\nINFRA_RAG_MCP_URL="https://mcp.home.example.com/mcp"\n'
                "RAG_MCP_TOKEN='real-token-value'\n",
                encoding="utf-8",
            )
            os.chmod(env_path, 0o600)
            url, token, timeout = load_config(env_path, environ={})
            self.assertEqual(url, "https://mcp.home.example.com/mcp")
            self.assertEqual(token, "real-token-value")
            self.assertEqual(timeout, 30.0)

    def test_rejects_placeholder_and_non_https_url(self) -> None:
        with self.assertRaises(ValueError):
            validate_url("http://mcp.home.example.com/mcp")
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "infra-rag-mcp.env"
            env_path.write_text("RAG_MCP_TOKEN=replace-me\n", encoding="utf-8")
            os.chmod(env_path, 0o600)
            with self.assertRaises(ValueError):
                load_config(env_path, environ={})

    def test_stdio_bridge_forwards_jsonrpc_and_handles_notifications_and_401(self) -> None:
        _MockMcpHandler.received_auth.clear()
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockMcpHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/mcp"
            stdin_lines = "\n".join(
                [
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                ]
            ) + "\n"

            stdout = io.StringIO()
            stderr = io.StringIO()
            rc = run_bridge(
                io.StringIO(stdin_lines),
                stdout,
                stderr,
                url=url,
                token=_MockMcpHandler.expected_token,
            )
            self.assertEqual(rc, 0)
            outputs = [json.loads(line) for line in stdout.getvalue().splitlines()]
            self.assertEqual(len(outputs), 2)
            self.assertEqual(outputs[0]["id"], 1)
            self.assertEqual(outputs[0]["result"]["serverInfo"]["name"], "infra-rag-mcp")
            self.assertEqual(outputs[1]["id"], 2)
            self.assertEqual(outputs[1]["result"]["tools"][0]["name"], "search_home_infra_knowledge")
            self.assertEqual(len(_MockMcpHandler.received_auth), 3)

            # Wrong token must return JSON-RPC error without leaking token value
            wrong_token = "wrong-token-do-not-leak"
            stdout_err = io.StringIO()
            run_bridge(
                io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/list"}) + "\n"),
                stdout_err,
                io.StringIO(),
                url=url,
                token=wrong_token,
            )
            err_resp = json.loads(stdout_err.getvalue().strip())
            self.assertEqual(err_resp["id"], 9)
            self.assertIn("401", err_resp["error"]["message"])
            self.assertNotIn(wrong_token, json.dumps(err_resp))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
