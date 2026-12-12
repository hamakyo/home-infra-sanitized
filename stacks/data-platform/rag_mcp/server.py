"""Read-only Governed RAG & Infra Governance MCP Server (Streamable HTTP JSON-RPC 2.0).

Security boundaries:
- Connects to PostgreSQL strictly as `rag_reader` (SELECT on `rag.*` and `mart.*` only)
- Mandatory Bearer token authentication (`RAG_MCP_TOKEN`) on `/mcp`
- Runs as non-root UID 10001, read-only rootfs, cap_drop ALL
"""

from __future__ import annotations

import hmac
import json
import os
from typing import Any

import psycopg2
import psycopg2.extras
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from search_lib import hybrid_search

PROTOCOL_VERSION = "2025-03-26"

TOOLS = [
    {
        "name": "search_home_infra_knowledge",
        "description": (
            "Search the governed Infra & home-infra knowledge base (architecture docs, ADRs, audits, "
            "and live Step 1 Infra DWH summaries) using hybrid pgvector + keyword RRF search. "
            "All returned passages are pre-redacted for secrets and PII."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural language search query in Japanese or English",
                },
                "top_k": {
                    "type": "integer",
                    "description": "Number of passages to return (1-10, default 5)",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                },
                "source_type": {
                    "type": "string",
                    "description": (
                        "Optional filter: home_infra_doc, home_infra_adr, home_infra_audit, "
                        "home_infra_overview, or infra_mart_snapshot"
                    ),
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_infra_governance_snapshot",
        "description": (
            "Return the latest read-only Infra governance KPIs from PostgreSQL mart.* "
            "(asset 3-way reconciliation, Authentik MFA posture, backup compliance, and latest RAG eval metrics)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_vulnerability_delta_report",
        "description": (
            "Return day-over-day Fleet vulnerability & vulnerable-software deltas, CISA KEV / FIRST EPSS "
            "enrichment, CVE MTTR summary, and GitHub Dependabot deltas from PostgreSQL mart.* "
            "for automated patch triage."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Max items per list (1-50, default 15)",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 15,
                },
                "include_baseline": {
                    "type": "boolean",
                    "description": "Include top current high-priority baseline CVEs & vulnerable software even when delta is 0",
                    "default": False,
                },
            },
        },
    },
]


def db_connect():
    return psycopg2.connect(
        host=os.environ.get("PGHOST", "infra-dwh-postgres"),
        port=int(os.environ.get("PGPORT", "5432")),
        dbname=os.environ.get("PGDATABASE", "infra_dwh"),
        user=os.environ.get("PGUSER", "rag_reader"),
        password=os.environ["PGPASSWORD"],
        options="-c default_transaction_read_only=on -c statement_timeout=5000",
    )


def check_bearer(request: Request) -> bool:
    expected = os.environ.get("RAG_MCP_TOKEN", "").strip()
    if not expected:
        return False
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return False
    token = auth[7:].strip()
    return hmac.compare_digest(token, expected)


def tool_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    top_k = max(1, min(int(args.get("top_k") or 5), 10))
    source_type = (args.get("source_type") or "").strip() or None
    with db_connect() as conn:
        hits = hybrid_search(conn, query, top_k=top_k, source_type=source_type)
    return {"query": query, "count": len(hits), "results": hits}


def tool_snapshot() -> dict[str, Any]:
    with db_connect() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM mart.mart_infra_kpi_daily ORDER BY snapshot_date DESC LIMIT 1;")
            kpi = dict(cur.fetchone() or {})
            cur.execute(
                "SELECT canonical_hostname, reconciliation_status, in_netbox, in_fleet, in_zabbix, netbox_role FROM mart.mart_asset_reconciliation ORDER BY canonical_hostname;"
            )
            assets = [dict(r) for r in cur.fetchall()]
            cur.execute(
                "SELECT username, user_type, posture_status, confirmed_mfa_devices, mfa_enabled FROM mart.mart_identity_posture ORDER BY is_human_account DESC, username;"
            )
            identities = [dict(r) for r in cur.fetchall()]
            cur.execute(
                "SELECT run_id, ran_at, embedding_model, query_count, hit_at_1, hit_at_3, hit_at_5, mrr_at_5, avg_latency_ms, leakage_violations, status FROM rag.eval_runs ORDER BY ran_at DESC LIMIT 1;"
            )
            rag_eval = dict(cur.fetchone() or {})
    return {
        "kpi": kpi,
        "assets": assets,
        "identities": identities,
        "latest_rag_eval": rag_eval,
    }


def tool_vulnerability_delta(args: dict[str, Any]) -> dict[str, Any]:
    limit = max(1, min(int(args.get("limit") or 15), 50))
    include_baseline = bool(args.get("include_baseline", False))
    top_kev_epss_limit = min(limit, 10)
    with db_connect() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT
                    MAX(snapshot_date) AS latest_snapshot_date,
                    MAX(prev_snapshot_date) AS previous_snapshot_date,
                    COUNT(*) FILTER (WHERE delta_status IN ('new', 'hosts_increased')) AS delta_cve_count,
                    COUNT(*) FILTER (WHERE is_actionable_delta) AS delta_priority_cve_count,
                    COUNT(*) FILTER (
                        WHERE priority_tier IN ('kev', 'high_epss', 'critical', 'high', 'multi_host')
                    ) AS total_priority_cves,
                    COUNT(*) FILTER (WHERE cisa_known_exploit) AS kev_cve_count,
                    COUNT(*) FILTER (WHERE COALESCE(epss_probability, 0) >= 0.20) AS high_epss_cve_count
                FROM mart.mart_vulnerability_delta;
                """
            )
            cve_summary = dict(cur.fetchone() or {})
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE is_actionable_delta) AS delta_software_count,
                    COUNT(*) AS total_tracked_software
                FROM mart.mart_vulnerable_software_delta;
                """
            )
            sw_summary = dict(cur.fetchone() or {})
            cur.execute(
                """
                SELECT cve, priority_tier, hosts_count, prev_hosts_count, hosts_delta,
                       cvss_score, epss_probability, epss_percentile,
                       cisa_known_exploit, kev_due_date, kev_ransomware_use,
                       delta_status, details_link
                FROM mart.mart_vulnerability_delta
                WHERE delta_status IN ('new', 'hosts_increased')
                ORDER BY is_actionable_delta DESC, cisa_known_exploit DESC,
                         epss_probability DESC NULLS LAST, hosts_count DESC, cvss_score DESC NULLS LAST, cve
                LIMIT %s;
                """,
                (limit,),
            )
            delta_cves = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT cve, priority_tier, hosts_count, cvss_score,
                       epss_probability, epss_percentile,
                       cisa_known_exploit, kev_due_date, kev_ransomware_use
                FROM mart.mart_vulnerability_posture
                WHERE cisa_known_exploit OR epss_probability IS NOT NULL
                ORDER BY cisa_known_exploit DESC, epss_probability DESC NULLS LAST,
                         hosts_count DESC, cvss_score DESC NULLS LAST, cve
                LIMIT %s;
                """,
                (top_kev_epss_limit,),
            )
            top_kev_epss_cves = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT metric_date, total_cves, open_cves, resolved_cves,
                       kev_open_cves, high_epss_open_cves,
                       avg_mttr_days, median_mttr_days, max_mttr_days,
                       avg_open_age_days, max_open_age_days
                FROM mart.mart_vulnerability_mttr
                WHERE scope = 'overall'
                LIMIT 1;
                """
            )
            mttr_summary = dict(cur.fetchone() or {})
            cur.execute(
                """
                SELECT software_id, software_name, software_version, package_source,
                       hosts_count, prev_hosts_count, vuln_count, prev_vuln_count, vuln_delta,
                       top_cve, delta_status
                FROM mart.mart_vulnerable_software_delta
                WHERE is_actionable_delta
                ORDER BY hosts_count DESC, vuln_delta DESC, vuln_count DESC, software_name
                LIMIT %s;
                """,
                (limit,),
            )
            delta_software = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT package_source, package_count, total_vulns, multi_host_packages
                FROM mart.mart_vulnerable_software_by_source
                WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM mart.mart_vulnerable_software_by_source)
                ORDER BY total_vulns DESC, package_source;
                """
            )
            by_source = [dict(r) for r in cur.fetchall()]

            baseline_cves = []
            baseline_software = []
            if include_baseline:
                cur.execute(
                    """
                    SELECT cve, priority_tier, hosts_count, cvss_score,
                           epss_probability, epss_percentile, cisa_known_exploit,
                           kev_due_date, details_link
                    FROM mart.mart_vulnerability_delta
                    WHERE priority_tier IN ('kev', 'high_epss', 'critical', 'high', 'multi_host')
                    ORDER BY cisa_known_exploit DESC, epss_probability DESC NULLS LAST,
                             hosts_count DESC, cvss_score DESC NULLS LAST, cve
                    LIMIT %s;
                    """,
                    (limit,),
                )
                baseline_cves = [dict(r) for r in cur.fetchall()]
                cur.execute(
                    """
                    SELECT software_id, software_name, software_version, package_source,
                           hosts_count, vuln_count, top_cve
                    FROM mart.mart_vulnerable_software_delta
                    ORDER BY hosts_count DESC, vuln_count DESC, software_name
                    LIMIT %s;
                    """,
                    (limit,),
                )
                baseline_software = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    MAX(snapshot_date) AS latest_date,
                    MAX(prev_snapshot_date) AS prev_date,
                    COUNT(*) AS open_total,
                    COUNT(*) FILTER (WHERE severity IN ('critical', 'high')) AS open_critical_high,
                    COUNT(*) FILTER (WHERE is_actionable_delta) AS delta_critical_high,
                    COUNT(*) FILTER (WHERE cisa_known_exploit) AS kev_count,
                    COUNT(*) FILTER (WHERE COALESCE(epss_probability, 0) >= 0.20) AS high_epss_count
                FROM mart.mart_github_dependabot_delta;
                """
            )
            gh_summary = dict(cur.fetchone() or {})
            cur.execute(
                """
                SELECT repo_name, open_alerts, critical_count, high_count, medium_count, low_count,
                       new_critical_high_count, ecosystems
                FROM mart.mart_github_dependabot_by_repo
                ORDER BY critical_count DESC, high_count DESC, open_alerts DESC, repo_name;
                """
            )
            gh_by_repo = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """
                SELECT repo_name, alert_number, severity, cvss_score, ghsa_id, cve_id,
                       cisa_known_exploit, epss_probability,
                       package_ecosystem, package_name, manifest_path,
                       vulnerable_version_range, first_patched_version, summary, html_url
                FROM mart.mart_github_dependabot_delta
                WHERE is_actionable_delta
                ORDER BY cisa_known_exploit DESC, epss_probability DESC NULLS LAST,
                         CASE severity WHEN 'critical' THEN 1 ELSE 2 END,
                         cvss_score DESC NULLS LAST, repo_name, alert_number
                LIMIT %s;
                """,
                (limit,),
            )
            gh_delta_alerts = [dict(r) for r in cur.fetchall()]
            gh_baseline_crit_high = []
            if include_baseline:
                cur.execute(
                    """
                    SELECT repo_name, alert_number, severity, cvss_score, ghsa_id, cve_id,
                           cisa_known_exploit, epss_probability,
                           package_ecosystem, package_name, first_patched_version, summary, html_url
                    FROM mart.mart_github_dependabot_delta
                    WHERE severity IN ('critical', 'high') OR cisa_known_exploit OR COALESCE(epss_probability, 0) >= 0.20
                    ORDER BY cisa_known_exploit DESC, epss_probability DESC NULLS LAST,
                             CASE severity WHEN 'critical' THEN 1 ELSE 2 END,
                             cvss_score DESC NULLS LAST, repo_name, alert_number
                    LIMIT %s;
                    """,
                    (limit,),
                )
                gh_baseline_crit_high = [dict(r) for r in cur.fetchall()]

    return {
        "latest_snapshot_date": cve_summary.get("latest_snapshot_date"),
        "previous_snapshot_date": cve_summary.get("previous_snapshot_date"),
        "delta_cve_count": int(cve_summary.get("delta_cve_count") or 0),
        "delta_priority_cve_count": int(cve_summary.get("delta_priority_cve_count") or 0),
        "total_priority_cves": int(cve_summary.get("total_priority_cves") or 0),
        "kev_cve_count": int(cve_summary.get("kev_cve_count") or 0),
        "high_epss_cve_count": int(cve_summary.get("high_epss_cve_count") or 0),
        "top_kev_epss_cves": top_kev_epss_cves,
        "mttr_summary": mttr_summary,
        "delta_software_count": int(sw_summary.get("delta_software_count") or 0),
        "total_tracked_software": int(sw_summary.get("total_tracked_software") or 0),
        "delta_cves": delta_cves,
        "delta_software": delta_software,
        "by_source": by_source,
        "baseline_priority_cves": baseline_cves,
        "baseline_top_software": baseline_software,
        "github_dependabot_latest_date": gh_summary.get("latest_date"),
        "github_dependabot_prev_date": gh_summary.get("prev_date"),
        "github_dependabot_open_total": int(gh_summary.get("open_total") or 0),
        "github_dependabot_open_critical_high": int(gh_summary.get("open_critical_high") or 0),
        "github_dependabot_delta_critical_high_count": int(gh_summary.get("delta_critical_high") or 0),
        "github_dependabot_kev_count": int(gh_summary.get("kev_count") or 0),
        "github_dependabot_high_epss_count": int(gh_summary.get("high_epss_count") or 0),
        "github_dependabot_by_repo": gh_by_repo,
        "github_dependabot_delta_alerts": gh_delta_alerts,
        "github_dependabot_baseline_critical_high": gh_baseline_crit_high,
    }


async def health(request: Request) -> JSONResponse:
    try:
        with db_connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM rag.chunks;")
                chunks = cur.fetchone()[0]
        return JSONResponse({"status": "ok", "indexed_chunks": chunks})
    except Exception as exc:
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)


async def mcp_endpoint(request: Request) -> Response:
    if not check_bearer(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    if request.method == "GET":
        return JSONResponse({"status": "ok", "protocol": "mcp-streamable-http"})

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )

    req_id = body.get("id")
    method = body.get("method", "")
    params = body.get("params") or {}

    # Notifications have no id and expect 202 Accepted
    if method.startswith("notifications/") or (req_id is None and method != "initialize"):
        return Response(status_code=202)

    if method == "initialize":
        client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_ver,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "infra-rag-mcp", "version": "1.0.0"},
                },
            }
        )

    if method == "ping":
        return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": {}})

    if method == "tools/list":
        return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "search_home_infra_knowledge":
                data = tool_search(args)
            elif name == "get_infra_governance_snapshot":
                data = tool_snapshot()
            elif name == "get_vulnerability_delta_report":
                data = tool_vulnerability_delta(args)
            else:
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                    }
                )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
                        "isError": False,
                    },
                }
            )
        except Exception as exc:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Tool error: {exc}"}],
                        "isError": True,
                    },
                }
            )

    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    )


app = Starlette(
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/mcp", mcp_endpoint, methods=["GET", "POST"]),
    ]
)
