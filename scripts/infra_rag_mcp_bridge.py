#!/usr/bin/env python3
"""Stdio-to-Streamable-HTTP bridge for home-infra's read-only infra-rag-mcp.

Reads newline-delimited JSON-RPC 2.0 messages from stdin, forwards them over
HTTPS with a Bearer token loaded from a 0600 env file, and writes JSON-RPC
responses to stdout. Never logs or prints secret token values.

Configuration env file (default: ~/.config/home-infra/infra-rag-mcp.env, mode 0600):
  INFRA_RAG_MCP_URL=https://mcp.home.example.com/mcp
  RAG_MCP_TOKEN=<token>
"""

from __future__ import annotations

import json
import os
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, TextIO

DEFAULT_ENV_FILE = Path.home() / ".config" / "home-infra" / "infra-rag-mcp.env"
DEFAULT_URL = "https://mcp.home.example.com/mcp"
DEFAULT_TIMEOUT = 30.0
PLACEHOLDER_PREFIXES = ("replace-", "changeme", "dummy", "example")


def parse_env_file(path: Path) -> dict[str, str]:
    """Load KEY=VALUE pairs from a strictly 0600 (owner-only) env file."""
    resolved = path.expanduser()
    if not resolved.is_file():
        raise FileNotFoundError(f"MCP env file not found: {resolved}")

    mode = stat.S_IMODE(resolved.stat().st_mode)
    if mode & 0o077:
        raise PermissionError(
            f"Refusing to read {resolved}: permissions {oct(mode)} are too open (require 0600)"
        )

    values: dict[str, str] = {}
    for raw_line in resolved.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def validate_url(url: str, *, allow_insecure_localhost: bool = False) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https" and parsed.netloc:
        return url
    if (
        allow_insecure_localhost
        and parsed.scheme == "http"
        and parsed.hostname in ("127.0.0.1", "localhost")
    ):
        return url
    raise ValueError(f"Refusing non-HTTPS MCP URL: {url!r}")


def load_config(
    env_file: Path | None = None,
    environ: dict[str, str] | None = None,
) -> tuple[str, str, float]:
    env = os.environ if environ is None else environ
    cfg_path = Path(env.get("INFRA_RAG_MCP_ENV_FILE", str(env_file or DEFAULT_ENV_FILE)))
    file_vars = parse_env_file(cfg_path)

    allow_local = env.get("INFRA_RAG_MCP_ALLOW_INSECURE_LOCALHOST") == "1"
    url = validate_url(
        file_vars.get("INFRA_RAG_MCP_URL") or env.get("INFRA_RAG_MCP_URL") or DEFAULT_URL,
        allow_insecure_localhost=allow_local,
    )
    token = (file_vars.get("RAG_MCP_TOKEN") or "").strip()
    if not token or token.lower().startswith(PLACEHOLDER_PREFIXES):
        raise ValueError("RAG_MCP_TOKEN is missing or placeholder in MCP env file")

    raw_timeout = file_vars.get("INFRA_RAG_MCP_TIMEOUT") or env.get("INFRA_RAG_MCP_TIMEOUT")
    timeout = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT
    return url, token, timeout


def forward_jsonrpc(
    payload: dict[str, Any],
    *,
    url: str,
    token: str,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any] | None:
    """POST one JSON-RPC message to the remote MCP endpoint."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "home-infra-rag-mcp-bridge/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            raw = resp.read().decode("utf-8").strip()
            if status == 202 or not raw:
                return None
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        if "id" not in payload or payload.get("id") is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "error": {
                "code": -32000,
                "message": f"Remote MCP HTTP error: status={exc.code}",
            },
        }
    except Exception as exc:
        if "id" not in payload or payload.get("id") is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "error": {
                "code": -32000,
                "message": f"Remote MCP request failed: {type(exc).__name__}",
            },
        }


def run_bridge(
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    *,
    url: str,
    token: str,
    timeout: float = DEFAULT_TIMEOUT,
) -> int:
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
            stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            stdout.flush()
            continue

        if not isinstance(payload, dict):
            continue

        response = forward_jsonrpc(payload, url=url, token=token, timeout=timeout)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def main() -> int:
    try:
        url, token, timeout = load_config()
    except Exception as exc:
        sys.stderr.write(f"infra_rag_mcp_bridge config error: {exc}\n")
        return 1
    return run_bridge(sys.stdin, sys.stdout, sys.stderr, url=url, token=token, timeout=timeout)


if __name__ == "__main__":
    raise SystemExit(main())
