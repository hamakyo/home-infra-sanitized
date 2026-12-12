#!/usr/bin/env python3
"""Read-only 5-source Infra ingestion into PostgreSQL `raw` schema via dlt."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path
from collections.abc import Iterable
from typing import Any

import dlt
import psycopg2
import requests

JST = dt.timezone(dt.timedelta(hours=9))
NOW_UTC = dt.datetime.now(dt.timezone.utc)
SNAPSHOT_DATE = NOW_UTC.astimezone(JST).date().isoformat()
INGESTED_AT = NOW_UTC.isoformat()
TIMEOUT = 15
HTTP_MAX_ATTEMPTS = 3
HTTP_BACKOFF_BASE_SEC = 1.0
HTTP_RETRY_AFTER_CAP_SEC = 30.0
HTTP_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
CISA_KEV_URL = os.environ.get(
    "CISA_KEV_URL",
    "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json",
)
FIRST_EPSS_URL = os.environ.get(
    "FIRST_EPSS_URL",
    "https://api.first.org/data/v1/epss",
)
EPSS_BATCH_SIZE = 100
CVE_ID_RE = re.compile(r"^CVE-\d{4}-\d{4,}$", re.IGNORECASE)
PUBLIC_FEED_HEADERS = {
    "User-Agent": "home-infra-dwh/1.0",
    "Accept": "application/json",
}


def env_req(key: str) -> str:
    val = os.environ.get(key, "").strip()
    if not val:
        raise RuntimeError(f"Missing required environment variable: {key}")
    return val


def _retry_delay_sec(attempt: int, retry_after: str | None = None, backoff_base: float = HTTP_BACKOFF_BASE_SEC) -> float:
    if retry_after:
        try:
            parsed = float(retry_after.strip())
            if parsed > 0:
                return min(parsed, HTTP_RETRY_AFTER_CAP_SEC)
        except ValueError:
            pass
    return backoff_base * (2 ** (attempt - 1))


def _request_with_retry(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    json_payload: dict[str, Any] | None = None,
    timeout: int = TIMEOUT,
    max_attempts: int = HTTP_MAX_ATTEMPTS,
    backoff_base: float = HTTP_BACKOFF_BASE_SEC,
) -> requests.Response:
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_payload,
                timeout=timeout,
            )
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            if attempt >= max_attempts:
                raise
            delay = _retry_delay_sec(attempt, backoff_base=backoff_base)
            print(
                f"WARN: HTTP {method} {url} failed ({exc.__class__.__name__}), "
                f"retrying in {delay:.1f}s ({attempt}/{max_attempts})"
            )
            time.sleep(delay)
            continue

        if resp.status_code in HTTP_RETRY_STATUSES and attempt < max_attempts:
            delay = _retry_delay_sec(
                attempt,
                retry_after=resp.headers.get("Retry-After"),
                backoff_base=backoff_base,
            )
            print(
                f"WARN: HTTP {method} {url} returned {resp.status_code}, "
                f"retrying in {delay:.1f}s ({attempt}/{max_attempts})"
            )
            time.sleep(delay)
            continue

        return resp

    raise RuntimeError(f"HTTP {method} {url} exhausted {max_attempts} attempts")


def get_json(
    url: str,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    *,
    timeout: int = TIMEOUT,
) -> Any:
    resp = _request_with_retry("GET", url, headers=headers, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str]) -> Any:
    resp = _request_with_retry("POST", url, headers=headers, json_payload=payload)
    resp.raise_for_status()
    return resp.json()


def ensure_empty_raw_tables(dsn: str) -> None:
    """Guarantee tables that may legitimately have 0 rows (e.g. MFA devices, problems) exist."""
    ddl = """
    CREATE TABLE IF NOT EXISTS raw.authentik_authenticators (
        snapshot_date TEXT NOT NULL,
        device_pk TEXT NOT NULL,
        user_pk BIGINT,
        device_name TEXT,
        verbose_name TEXT,
        confirmed BOOLEAN,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.zabbix_problems (
        snapshot_date TEXT NOT NULL,
        eventid TEXT NOT NULL,
        objectid TEXT,
        clock_epoch BIGINT,
        problem_name TEXT,
        severity INTEGER,
        acknowledged INTEGER,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.n8n_workflows (
        workflow_id TEXT NOT NULL,
        workflow_name TEXT,
        active BOOLEAN,
        created_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.n8n_executions (
        execution_id BIGINT NOT NULL,
        workflow_id TEXT,
        mode TEXT,
        status TEXT,
        finished BOOLEAN,
        started_at TIMESTAMPTZ,
        stopped_at TIMESTAMPTZ,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.github_repos (
        snapshot_date TEXT NOT NULL,
        repo_name TEXT NOT NULL,
        full_name TEXT,
        is_private BOOLEAN,
        is_archived BOOLEAN,
        is_fork BOOLEAN,
        default_branch TEXT,
        primary_language TEXT,
        stargazers_count INTEGER,
        forks_count INTEGER,
        open_issues_count INTEGER,
        size_kb INTEGER,
        created_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ,
        pushed_at TIMESTAMPTZ,
        html_url TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.github_commits (
        repo_name TEXT NOT NULL,
        sha TEXT NOT NULL,
        commit_date_jst TEXT,
        committed_at TIMESTAMPTZ,
        author_login TEXT,
        is_merge_commit BOOLEAN,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.github_issues_prs (
        snapshot_date TEXT NOT NULL,
        repo_name TEXT NOT NULL,
        number INTEGER NOT NULL,
        item_type TEXT,
        state TEXT,
        is_merged BOOLEAN,
        title TEXT,
        labels_csv TEXT,
        created_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ,
        closed_at TIMESTAMPTZ,
        merged_at TIMESTAMPTZ,
        html_url TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.github_workflow_runs (
        run_id BIGINT NOT NULL,
        repo_name TEXT,
        workflow_name TEXT,
        event TEXT,
        status TEXT,
        conclusion TEXT,
        head_branch TEXT,
        created_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ,
        run_started_at TIMESTAMPTZ,
        duration_sec DOUBLE PRECISION,
        html_url TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.github_traffic_daily (
        repo_name TEXT NOT NULL,
        metric_date TEXT NOT NULL,
        views_count INTEGER,
        views_uniques INTEGER,
        clones_count INTEGER,
        clones_uniques INTEGER,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.github_dependabot_alerts (
        snapshot_date TEXT NOT NULL,
        repo_name TEXT NOT NULL,
        alert_number BIGINT NOT NULL,
        state TEXT,
        severity TEXT,
        cvss_score DOUBLE PRECISION,
        ghsa_id TEXT,
        cve_id TEXT,
        package_ecosystem TEXT,
        package_name TEXT,
        manifest_path TEXT,
        vulnerable_version_range TEXT,
        first_patched_version TEXT,
        summary TEXT,
        html_url TEXT,
        created_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ,
        ingested_at TIMESTAMPTZ
    );
    
    CREATE TABLE IF NOT EXISTS raw.fileserver_backup_runs (
        run_file TEXT NOT NULL,
        started_at_jst TEXT,
        mode TEXT,
        status TEXT,
        source_path TEXT,
        source_bytes BIGINT,
        file_count BIGINT,
        snapshot_id TEXT,
        pruned BOOLEAN,
        duration_sec DOUBLE PRECISION,
        message TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.repolica_runs (
        run_file TEXT NOT NULL,
        started_at_jst TEXT,
        mode TEXT,
        status TEXT,
        sync_rc BIGINT,
        status_rc BIGINT,
        total_repos BIGINT,
        healthy_repos BIGINT,
        behind_repos BIGINT,
        diverged_repos BIGINT,
        error_repos BIGINT,
        unhealthy_count BIGINT,
        duration_sec DOUBLE PRECISION,
        message TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.repolica_repo_states (
        run_file TEXT NOT NULL,
        started_at_jst TEXT,
        repository TEXT NOT NULL,
        target TEXT NOT NULL,
        state TEXT,
        source_refs BIGINT,
        target_refs BIGINT,
        ref_diff BIGINT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.opencode_job_runs (
        run_file TEXT NOT NULL,
        job_name TEXT,
        started_at_jst TEXT,
        ok BOOLEAN,
        model_used TEXT,
        is_sakura_primary BOOLEAN,
        used_fallback BOOLEAN,
        attempts_count BIGINT,
        sakura_attempts_count BIGINT,
        duration_sec DOUBLE PRECISION,
        tokens_total BIGINT,
        tokens_input BIGINT,
        tokens_output BIGINT,
        tokens_reasoning BIGINT,
        tokens_cache_read BIGINT,
        tokens_cache_write BIGINT,
        cost_usd DOUBLE PRECISION,
        discord_status TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.dwh_pipeline_runs (
        run_file TEXT NOT NULL,
        started_at_jst TEXT,
        finished_at_jst TEXT,
        status TEXT,
        returncode BIGINT,
        duration_sec DOUBLE PRECISION,
        dbt_pass BIGINT,
        dbt_warn BIGINT,
        dbt_fail BIGINT,
        dbt_error BIGINT,
        rag_documents BIGINT,
        rag_chunks BIGINT,
        rag_embedded_new BIGINT,
        rag_skipped_cached BIGINT,
        rag_embedding_api_calls BIGINT,
        rag_redactions_applied BIGINT,
        rag_hit_at_1_pct DOUBLE PRECISION,
        rag_hit_at_3_pct DOUBLE PRECISION,
        rag_mrr_at_5 DOUBLE PRECISION,
        rag_avg_latency_ms DOUBLE PRECISION,
        rag_leakage_violations BIGINT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.cisa_kev_catalog (
        cve_id TEXT NOT NULL,
        vendor_project TEXT,
        product TEXT,
        vulnerability_name TEXT,
        date_added TEXT,
        due_date TEXT,
        known_ransomware_campaign_use TEXT,
        catalog_version TEXT,
        ingested_at TIMESTAMPTZ
    );
    CREATE TABLE IF NOT EXISTS raw.epss_scores (
        snapshot_date TEXT NOT NULL,
        cve TEXT NOT NULL,
        epss_probability DOUBLE PRECISION,
        epss_percentile DOUBLE PRECISION,
        model_date TEXT,
        ingested_at TIMESTAMPTZ
    );
"""
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    with conn:
        with conn.cursor() as cur:
            cur.execute(ddl)


@dlt.resource(name="authentik_users", write_disposition="merge", primary_key=["snapshot_date", "user_pk"])
def authentik_users():
    base = env_req("AUTHENTIK_API_URL").rstrip("/")
    headers = {"Authorization": f"Bearer {env_req('AUTHENTIK_API_TOKEN')}"}
    data = get_json(f"{base}/core/users/", headers, params={"page_size": 100})
    for u in data.get("results") or []:
        groups = [g.get("name", "") for g in (u.get("groups_obj") or [])]
        yield {
            "snapshot_date": SNAPSHOT_DATE,
            "user_pk": int(u["pk"]),
            "username": u.get("username"),
            "name": u.get("name"),
            "user_type": u.get("type"),
            "is_active": bool(u.get("is_active", False)),
            "is_superuser": bool(u.get("is_superuser", False)),
            "last_login": u.get("last_login"),
            "date_joined": u.get("date_joined"),
            "groups_csv": ",".join(sorted(g for g in groups if g)),
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(name="authentik_authenticators", write_disposition="merge", primary_key=["snapshot_date", "device_pk"])
def authentik_authenticators():
    base = env_req("AUTHENTIK_API_URL").rstrip("/")
    headers = {"Authorization": f"Bearer {env_req('AUTHENTIK_API_TOKEN')}"}
    users = get_json(f"{base}/core/users/", headers, params={"page_size": 100}).get("results") or []
    for u in users:
        user_pk = int(u["pk"])
        items = get_json(f"{base}/authenticators/admin/all/", headers, params={"user": user_pk})
        if isinstance(items, dict):
            items = items.get("results") or []
        for d in items:
            model_name = d.get("meta_model_name") or d.get("type") or "device"
            yield {
                "snapshot_date": SNAPSHOT_DATE,
                "device_pk": f"{model_name}:{d.get('pk')}",
                "user_pk": user_pk,
                "device_name": d.get("name"),
                "verbose_name": d.get("verbose_name"),
                "confirmed": bool(d.get("confirmed", False)),
                "ingested_at": INGESTED_AT,
            }


@dlt.resource(name="authentik_events", write_disposition="merge", primary_key="event_pk")
def authentik_events():
    base = env_req("AUTHENTIK_API_URL").rstrip("/")
    headers = {"Authorization": f"Bearer {env_req('AUTHENTIK_API_TOKEN')}"}
    data = get_json(f"{base}/events/events/", headers, params={"page_size": 200})
    for e in data.get("results") or []:
        user_obj = e.get("user") or {}
        yield {
            "event_pk": str(e["pk"]),
            "action": e.get("action"),
            "created": e.get("created"),
            "username": user_obj.get("username"),
            "client_ip": e.get("client_ip"),
            "app": e.get("app"),
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(name="netbox_devices", write_disposition="merge", primary_key=["snapshot_date", "device_id"])
def netbox_devices():
    base = env_req("NETBOX_API_URL").rstrip("/")
    headers = {"Authorization": f"Token {env_req('NETBOX_API_TOKEN')}"}
    data = get_json(f"{base}/dcim/devices/", headers, params={"limit": 200})
    for d in data.get("results") or []:
        yield {
            "snapshot_date": SNAPSHOT_DATE,
            "device_id": int(d["id"]),
            "device_name": d.get("name"),
            "role_name": (d.get("role") or {}).get("name"),
            "device_type": (d.get("device_type") or {}).get("display"),
            "status": (d.get("status") or {}).get("value"),
            "primary_ip": (d.get("primary_ip") or {}).get("address"),
            "site_name": (d.get("site") or {}).get("name"),
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(name="fleet_hosts", write_disposition="merge", primary_key=["snapshot_date", "host_id"])
def fleet_hosts():
    base = env_req("FLEET_API_URL").rstrip("/")
    headers = {"Authorization": f"Bearer {env_req('FLEET_API_TOKEN')}"}
    data = get_json(f"{base}/hosts", headers)
    for h in data.get("hosts") or []:
        issues = h.get("issues") or {}
        yield {
            "snapshot_date": SNAPSHOT_DATE,
            "host_id": int(h["id"]),
            "hostname": h.get("hostname"),
            "display_name": h.get("display_name"),
            "platform": h.get("platform"),
            "os_version": h.get("os_version"),
            "osquery_version": h.get("osquery_version"),
            "status": h.get("status"),
            "seen_time": h.get("seen_time"),
            "disk_free_gb": float(h.get("gigs_disk_space_available") or 0.0),
            "disk_free_pct": float(h.get("percent_disk_space_available") or 0.0),
            "failing_policies_count": int(issues.get("failing_policies_count") or 0),
            "critical_vulnerabilities_count": int(issues.get("critical_vulnerabilities_count") or 0),
            "total_issues_count": int(issues.get("total_issues_count") or 0),
            "ingested_at": INGESTED_AT,
        }


_FLEET_VULNERABILITIES_CACHE: list[dict[str, Any]] | None = None


def _load_fleet_vulnerabilities() -> list[dict[str, Any]]:
    global _FLEET_VULNERABILITIES_CACHE
    if _FLEET_VULNERABILITIES_CACHE is not None:
        return _FLEET_VULNERABILITIES_CACHE
    base = env_req("FLEET_API_URL").rstrip("/")
    headers = {"Authorization": f"Bearer {env_req('FLEET_API_TOKEN')}"}
    data = get_json(
        f"{base}/vulnerabilities",
        headers,
        params={"per_page": 200, "order_key": "hosts_count", "order_direction": "desc"},
    )
    rows: list[dict[str, Any]] = []
    for v in data.get("vulnerabilities") or []:
        rows.append(
            {
                "snapshot_date": SNAPSHOT_DATE,
                "cve": v.get("cve"),
                "hosts_count": int(v.get("hosts_count") or 0),
                "cvss_score": float(v["cvss_score"]) if v.get("cvss_score") is not None else None,
                "epss_probability": float(v["epss_probability"]) if v.get("epss_probability") is not None else None,
                "cisa_known_exploit": bool(v.get("cisa_known_exploit", False)),
                "details_link": v.get("details_link"),
                "created_at": v.get("created_at"),
                "hosts_count_updated_at": v.get("hosts_count_updated_at"),
                "ingested_at": INGESTED_AT,
            }
        )
    _FLEET_VULNERABILITIES_CACHE = rows
    return rows


@dlt.resource(name="fleet_vulnerabilities", write_disposition="merge", primary_key=["snapshot_date", "cve"], columns={"cvss_score": {"data_type": "double", "nullable": True}, "epss_probability": {"data_type": "double", "nullable": True}, "cisa_known_exploit": {"data_type": "bool", "nullable": True}})
def fleet_vulnerabilities():
    for row in _load_fleet_vulnerabilities():
        yield row


@dlt.resource(name="fleet_vulnerable_software", write_disposition="merge", primary_key=["snapshot_date", "software_id"])
def fleet_vulnerable_software():
    base = env_req("FLEET_API_URL").rstrip("/")
    headers = {"Authorization": f"Bearer {env_req('FLEET_API_TOKEN')}"}
    data = get_json(
        f"{base}/software",
        headers,
        params={"vulnerable": "true", "per_page": 100, "order_key": "hosts_count", "order_direction": "desc"},
    )
    for s in data.get("software") or []:
        vulns = s.get("vulnerabilities") or []
        top_cve = vulns[0].get("cve") if vulns else None
        yield {
            "snapshot_date": SNAPSHOT_DATE,
            "software_id": int(s["id"]),
            "name": s.get("name"),
            "version": s.get("version"),
            "source": s.get("source"),
            "hosts_count": int(s.get("hosts_count") or 0),
            "vuln_count": len(vulns),
            "top_cve": top_cve,
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(name="zabbix_hosts", write_disposition="merge", primary_key=["snapshot_date", "hostid"])
def zabbix_hosts():
    url = env_req("ZABBIX_API_URL")
    headers = {"Authorization": f"Bearer {env_req('ZABBIX_API_TOKEN')}"}
    res = post_json(
        url,
        {
            "jsonrpc": "2.0",
            "method": "host.get",
            "params": {
                "output": ["hostid", "host", "name", "status", "active_available"],
                "selectInterfaces": ["ip", "available"],
            },
            "id": 1,
        },
        headers,
    )
    for h in res.get("result") or []:
        ifaces = h.get("interfaces") or []
        ip = ifaces[0].get("ip") if ifaces else None
        avail = int(ifaces[0].get("available") or 0) if ifaces else 0
        yield {
            "snapshot_date": SNAPSHOT_DATE,
            "hostid": str(h["hostid"]),
            "host": h.get("host"),
            "display_name": h.get("name"),
            "status": int(h.get("status") or 0),
            "active_available": int(h.get("active_available") or 0),
            "interface_ip": ip,
            "interface_available": avail,
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(name="zabbix_problems", write_disposition="merge", primary_key=["snapshot_date", "eventid"])
def zabbix_problems():
    url = env_req("ZABBIX_API_URL")
    headers = {"Authorization": f"Bearer {env_req('ZABBIX_API_TOKEN')}"}
    res = post_json(
        url,
        {
            "jsonrpc": "2.0",
            "method": "problem.get",
            "params": {
                "output": ["eventid", "objectid", "clock", "name", "severity", "acknowledged"],
                "recent": True,
            },
            "id": 2,
        },
        headers,
    )
    for p in res.get("result") or []:
        yield {
            "snapshot_date": SNAPSHOT_DATE,
            "eventid": str(p["eventid"]),
            "objectid": str(p.get("objectid") or ""),
            "clock_epoch": int(p.get("clock") or 0),
            "problem_name": p.get("name"),
            "severity": int(p.get("severity") or 0),
            "acknowledged": int(p.get("acknowledged") or 0),
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(name="backup_runs", write_disposition="merge", primary_key="run_file", columns={"finished_at_jst": {"data_type": "text", "nullable": True}, "error_message": {"data_type": "text", "nullable": True}, "snapshot_id": {"data_type": "text", "nullable": True}})
def backup_runs():
    runs_dir = Path(os.environ.get("BACKUP_RUNS_DIR", "/backup-runs"))
    if not runs_dir.exists():
        return
    for p in sorted(runs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        manifest = d.get("manifest") or {}
        dbs = manifest.get("databases") or {}
        total_bytes = sum(int((v or {}).get("bytes") or 0) for v in dbs.values())
        restic_info = d.get("restic") or {}
        yield {
            "run_file": p.name,
            "started_at_jst": d.get("started_at_jst"),
            "finished_at_jst": d.get("finished_at_jst"),
            "mode": d.get("mode"),
            "status": d.get("status"),
            "duration_sec": float(d.get("duration_sec") or 0.0),
            "snapshot_id": restic_info.get("snapshot_id") or d.get("snapshot_id"),
            "total_dump_bytes": total_bytes,
            "db_count": len(dbs),
            "zabbix_bytes": int((dbs.get("zabbix") or {}).get("bytes") or 0),
            "netbox_bytes": int((dbs.get("netbox") or {}).get("bytes") or 0),
            "authentik_bytes": int((dbs.get("authentik") or {}).get("bytes") or 0),
            "fleet_bytes": int((dbs.get("fleet") or {}).get("bytes") or 0),
            "infra_dwh_bytes": int((dbs.get("infra_dwh") or {}).get("bytes") or 0),
            "error_message": d.get("error"),
            "ingested_at": INGESTED_AT,
        }





@dlt.resource(
    name="fileserver_backup_runs",
    write_disposition="merge",
    primary_key="run_file",
    columns={
        "source_bytes": {"data_type": "bigint", "nullable": True},
        "file_count": {"data_type": "bigint", "nullable": True},
        "snapshot_id": {"data_type": "text", "nullable": True},
        "pruned": {"data_type": "bool", "nullable": True},
        "message": {"data_type": "text", "nullable": True},
    },
)
def fileserver_backup_runs():
    runs_dir = Path(os.environ.get("FILESERVER_BACKUP_RUNS_DIR", "/fileserver-backup-runs"))
    if not runs_dir.exists():
        return
    for p in sorted(runs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        sb = d.get("source_bytes")
        fc = d.get("file_count")
        yield {
            "run_file": p.name,
            "started_at_jst": d.get("started_at_jst"),
            "mode": d.get("mode") or "unknown",
            "status": d.get("status") or "unknown",
            "source_path": d.get("source") or "",
            "source_bytes": int(sb) if sb is not None else None,
            "file_count": int(fc) if fc is not None else None,
            "snapshot_id": d.get("snapshot_id"),
            "pruned": bool(d.get("pruned")) if d.get("pruned") is not None else None,
            "duration_sec": float(d.get("duration_sec") or 0.0),
            "message": d.get("message") or d.get("error") or "",
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(
    name="repolica_runs",
    write_disposition="merge",
    primary_key="run_file",
    columns={
        "message": {"data_type": "text", "nullable": True},
    },
)
def repolica_runs():
    runs_dir = Path(os.environ.get("REPOLICA_RUNS_DIR", "/repolica-runs"))
    if not runs_dir.exists():
        return
    for p in sorted(runs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        sm = d.get("summary") or {}
        yield {
            "run_file": p.name,
            "started_at_jst": d.get("started_at_jst"),
            "mode": d.get("mode") or "sync",
            "status": d.get("status") or "unknown",
            "sync_rc": int(d.get("sync_rc") or 0),
            "status_rc": int(d.get("status_rc") or 0),
            "total_repos": int(sm.get("total") or len(d.get("results") or [])),
            "healthy_repos": int(sm.get("healthy") or 0),
            "behind_repos": int(sm.get("behind") or 0),
            "diverged_repos": int(sm.get("diverged") or 0),
            "error_repos": int(sm.get("error") or 0),
            "unhealthy_count": int(d.get("unhealthy") or 0),
            "duration_sec": float(d.get("duration_sec") or 0.0),
            "message": d.get("message") or "",
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(
    name="repolica_repo_states",
    write_disposition="merge",
    primary_key=["run_file", "repository", "target"],
)
def repolica_repo_states():
    runs_dir = Path(os.environ.get("REPOLICA_RUNS_DIR", "/repolica-runs"))
    if not runs_dir.exists():
        return
    for p in sorted(runs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        started = d.get("started_at_jst")
        for r in d.get("results") or []:
            repo = (r.get("repository") or "").strip()
            target = (r.get("target") or "").strip()
            if not repo or not target:
                continue
            s_refs = int(r.get("source_refs") or 0)
            t_refs = int(r.get("target_refs") or 0)
            yield {
                "run_file": p.name,
                "started_at_jst": started,
                "repository": repo,
                "target": target,
                "state": r.get("state") or "unknown",
                "source_refs": s_refs,
                "target_refs": t_refs,
                "ref_diff": s_refs - t_refs,
                "ingested_at": INGESTED_AT,
            }


@dlt.resource(
    name="opencode_job_runs",
    write_disposition="merge",
    primary_key="run_file",
    columns={
        "model_used": {"data_type": "text", "nullable": True},
        "discord_status": {"data_type": "text", "nullable": True},
    },
)
def opencode_job_runs():
    runs_dir = Path(os.environ.get("OPENCODE_JOBS_DIR", "/opencode-jobs"))
    if not runs_dir.exists():
        return
    for p in sorted(runs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        job = (d.get("job") or "").strip()
        if not job:
            job = re.sub(r"-\d{8}-\d{6}\.json$", "", p.name)
        model_used = (d.get("model_used") or "").strip()
        attempts = d.get("attempts") or []
        sakura_attempts = sum(
            1 for a in attempts if str((a or {}).get("model") or "").startswith("sakura/")
        )
        if sakura_attempts == 0 and model_used.startswith("sakura/"):
            sakura_attempts = 1
        is_sakura_primary = bool(d.get("ok")) and model_used.startswith("sakura/") and len(attempts) <= 1
        used_fallback = (len(attempts) > 1) or (bool(model_used) and not model_used.startswith("sakura/"))
        tok = d.get("tokens") or {}
        cache = tok.get("cache") or {}
        yield {
            "run_file": p.name,
            "job_name": job,
            "started_at_jst": d.get("timestamp_jst"),
            "ok": bool(d.get("ok")),
            "model_used": model_used or None,
            "is_sakura_primary": is_sakura_primary,
            "used_fallback": used_fallback,
            "attempts_count": len(attempts) if attempts else 1,
            "sakura_attempts_count": sakura_attempts,
            "duration_sec": float(d.get("duration_sec") or 0.0),
            "tokens_total": int(tok.get("total") or 0),
            "tokens_input": int(tok.get("input") or 0),
            "tokens_output": int(tok.get("output") or 0),
            "tokens_reasoning": int(tok.get("reasoning") or 0),
            "tokens_cache_read": int(cache.get("read") or 0),
            "tokens_cache_write": int(cache.get("write") or 0),
            "cost_usd": float(d.get("cost") or 0.0),
            "discord_status": d.get("discord_status") or None,
            "ingested_at": INGESTED_AT,
        }


@dlt.resource(
    name="dwh_pipeline_runs",
    write_disposition="merge",
    primary_key="run_file",
    columns={
        "finished_at_jst": {"data_type": "text", "nullable": True},
        "rag_hit_at_1_pct": {"data_type": "double", "nullable": True},
        "rag_hit_at_3_pct": {"data_type": "double", "nullable": True},
        "rag_mrr_at_5": {"data_type": "double", "nullable": True},
        "rag_avg_latency_ms": {"data_type": "double", "nullable": True},
    },
)
def dwh_pipeline_runs():
    runs_dir = Path(os.environ.get("DWH_RUNS_DIR", "/dwh-runs"))
    if not runs_dir.exists():
        return
    for p in sorted(runs_dir.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        dbt_s = d.get("dbt_test_summary") or {}
        rag_s = d.get("rag_sync_summary") or {}
        eval_s = d.get("rag_eval_summary") or {}
        yield {
            "run_file": p.name,
            "started_at_jst": d.get("started_at_jst"),
            "finished_at_jst": d.get("finished_at_jst"),
            "status": d.get("status") or "unknown",
            "returncode": int(d.get("returncode") or 0),
            "duration_sec": float(d.get("duration_sec") or 0.0),
            "dbt_pass": int(dbt_s.get("pass") or 0),
            "dbt_warn": int(dbt_s.get("warn") or 0),
            "dbt_fail": int(dbt_s.get("fail") or 0),
            "dbt_error": int(dbt_s.get("error") or 0),
            "rag_documents": int(rag_s.get("documents") or 0),
            "rag_chunks": int(rag_s.get("chunks") or 0),
            "rag_embedded_new": int(rag_s.get("embedded_new") or 0),
            "rag_skipped_cached": int(rag_s.get("skipped_cached") or 0),
            "rag_embedding_api_calls": int(rag_s.get("embedding_api_calls") or 0),
            "rag_redactions_applied": int(rag_s.get("redactions_applied") or 0),
            "rag_hit_at_1_pct": float(eval_s["hit_at_1_pct"]) if eval_s.get("hit_at_1_pct") is not None else None,
            "rag_hit_at_3_pct": float(eval_s["hit_at_3_pct"]) if eval_s.get("hit_at_3_pct") is not None else None,
            "rag_mrr_at_5": float(eval_s["mrr_at_5"]) if eval_s.get("mrr_at_5") is not None else None,
            "rag_avg_latency_ms": float(eval_s["avg_latency_ms"]) if eval_s.get("avg_latency_ms") is not None else None,
            "rag_leakage_violations": int(eval_s.get("leakage_violations") or 0),
            "ingested_at": INGESTED_AT,
        }


def _n8n_ro_conn():
    pw = os.environ.get("N8N_RO_PASSWORD", "").strip()
    if not pw:
        return None
    return psycopg2.connect(
        host=os.environ.get("PGHOST", "infra-dwh-postgres"),
        port=int(os.environ.get("PGPORT", "5432")),
        dbname="n8n_app",
        user="n8n_ro",
        password=pw,
        options="-c default_transaction_read_only=on",
    )


@dlt.resource(name="n8n_workflows", write_disposition="merge", primary_key="workflow_id")
def n8n_workflows():
    conn = _n8n_ro_conn()
    if conn is None:
        return
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, name, active, "createdAt", "updatedAt"
                    FROM public.workflow_entity
                    WHERE COALESCE("isArchived", false) = false
                    ORDER BY id
                    """
                )
                for wid, wname, active, created_at, updated_at in cur.fetchall():
                    yield {
                        "workflow_id": str(wid),
                        "workflow_name": wname,
                        "active": bool(active),
                        "created_at": created_at.isoformat() if created_at else None,
                        "updated_at": updated_at.isoformat() if updated_at else None,
                        "ingested_at": INGESTED_AT,
                    }
    finally:
        conn.close()


@dlt.resource(
    name="n8n_executions",
    write_disposition="merge",
    primary_key="execution_id",
    columns={"started_at": {"data_type": "timestamp", "nullable": True}, "stopped_at": {"data_type": "timestamp", "nullable": True}},
)
def n8n_executions():
    conn = _n8n_ro_conn()
    if conn is None:
        return
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, "workflowId", mode, status, finished, "startedAt", "stoppedAt"
                    FROM public.execution_entity
                    WHERE "deletedAt" IS NULL
                    ORDER BY id DESC
                    LIMIT 2000
                    """
                )
                for eid, wid, mode, status, finished, started_at, stopped_at in cur.fetchall():
                    yield {
                        "execution_id": int(eid),
                        "workflow_id": str(wid) if wid else None,
                        "mode": mode,
                        "status": status,
                        "finished": bool(finished) if finished is not None else False,
                        "started_at": started_at.isoformat() if started_at else None,
                        "stopped_at": stopped_at.isoformat() if stopped_at else None,
                        "ingested_at": INGESTED_AT,
                    }
    finally:
        conn.close()


HARD_EXCLUDED_GITHUB_REPOS = frozenset({"private-sensitive-repo"})
_GITHUB_BUNDLE_CACHE: dict[str, list[dict[str, Any]]] | None = None


def _parse_iso_utc(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _github_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "home-infra-dwh/1.0",
    }


def _github_get_optional(url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> Any | None:
    resp = _request_with_retry("GET", url, headers=headers, params=params)
    if resp.status_code in (403, 404, 409, 422):
        return None
    resp.raise_for_status()
    return resp.json()


def _load_github_bundle() -> dict[str, list[dict[str, Any]]]:
    global _GITHUB_BUNDLE_CACHE
    if _GITHUB_BUNDLE_CACHE is not None:
        return _GITHUB_BUNDLE_CACHE

    bundle: dict[str, list[dict[str, Any]]] = {
        "repos": [],
        "commits": [],
        "issues_prs": [],
        "workflow_runs": [],
        "traffic_daily": [],
        "dependabot_alerts": [],
    }
    token = os.environ.get("GITHUB_ANALYTICS_TOKEN", "").strip()
    if not token:
        print("INFO: GITHUB_ANALYTICS_TOKEN is unset; skipping GitHub analytics ingestion.")
        _GITHUB_BUNDLE_CACHE = bundle
        return bundle

    owner = os.environ.get("GITHUB_ANALYTICS_OWNER", "infra-admin").strip().lower()
    env_excludes = {
        r.strip().lower()
        for r in os.environ.get("GITHUB_EXCLUDE_REPOS", "private-sensitive-repo").split(",")
        if r.strip()
    }
    excluded = HARD_EXCLUDED_GITHUB_REPOS | env_excludes
    headers = _github_headers(token)

    all_repos: list[dict[str, Any]] = []
    page = 1
    while True:
        chunk = get_json(
            "https://api.github.com/user/repos",
            headers=headers,
            params={"affiliation": "owner", "per_page": 100, "page": page, "sort": "pushed"},
        )
        if not isinstance(chunk, list) or not chunk:
            break
        all_repos.extend(chunk)
        if len(chunk) < 100:
            break
        page += 1

    cutoff_35d = NOW_UTC - dt.timedelta(days=35)
    cutoff_90d = NOW_UTC - dt.timedelta(days=90)
    since_35d_iso = cutoff_35d.strftime("%Y-%m-%dT%H:%M:%SZ")

    for r in all_repos:
        r_owner = ((r.get("owner") or {}).get("login") or "").lower()
        if r_owner != owner:
            continue
        name = str(r.get("name") or "")
        if not name or name.lower() in excluded:
            continue

        pushed_dt = _parse_iso_utc(r.get("pushed_at"))
        is_private = bool(r.get("private"))
        is_archived = bool(r.get("archived"))
        full_name = str(r.get("full_name") or f"{owner}/{name}")

        bundle["repos"].append(
            {
                "snapshot_date": SNAPSHOT_DATE,
                "repo_name": name,
                "full_name": full_name,
                "is_private": is_private,
                "is_archived": is_archived,
                "is_fork": bool(r.get("fork")),
                "default_branch": r.get("default_branch") or "",
                "primary_language": r.get("language") or "None",
                "stargazers_count": int(r.get("stargazers_count") or 0),
                "forks_count": int(r.get("forks_count") or 0),
                "open_issues_count": int(r.get("open_issues_count") or 0),
                "size_kb": int(r.get("size") or 0),
                "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"),
                "pushed_at": r.get("pushed_at"),
                "html_url": r.get("html_url") or "",
                "ingested_at": INGESTED_AT,
            }
        )

        if is_archived:
            continue

        # 1) Commits (last 35 days for recently pushed repos)
        if pushed_dt and pushed_dt >= cutoff_35d:
            commits_data = _github_get_optional(
                f"https://api.github.com/repos/{full_name}/commits",
                headers=headers,
                params={"since": since_35d_iso, "per_page": 100},
            )
            if isinstance(commits_data, list):
                for c in commits_data:
                    sha = c.get("sha")
                    if not sha:
                        continue
                    c_info = c.get("commit") or {}
                    c_date_str = (
                        ((c_info.get("committer") or {}).get("date"))
                        or ((c_info.get("author") or {}).get("date"))
                    )
                    c_dt = _parse_iso_utc(c_date_str)
                    date_jst = c_dt.astimezone(JST).date().isoformat() if c_dt else SNAPSHOT_DATE
                    author_login = (
                        ((c.get("author") or {}).get("login"))
                        or ((c_info.get("author") or {}).get("name"))
                        or "unknown"
                    )
                    parents = c.get("parents") or []
                    bundle["commits"].append(
                        {
                            "repo_name": name,
                            "sha": sha,
                            "commit_date_jst": date_jst,
                            "committed_at": c_date_str,
                            "author_login": str(author_login),
                            "is_merge_commit": len(parents) > 1,
                            "ingested_at": INGESTED_AT,
                        }
                    )

        # 2) Open Issues & PRs (only when open_issues_count > 0)
        seen_numbers: set[int] = set()
        if int(r.get("open_issues_count") or 0) > 0:
            issues_data = _github_get_optional(
                f"https://api.github.com/repos/{full_name}/issues",
                headers=headers,
                params={"state": "open", "per_page": 100},
            )
            if isinstance(issues_data, list):
                for it in issues_data:
                    num = int(it.get("number") or 0)
                    if not num:
                        continue
                    seen_numbers.add(num)
                    is_pr = "pull_request" in it
                    labels = sorted(
                        str(lb.get("name"))
                        for lb in (it.get("labels") or [])
                        if isinstance(lb, dict) and lb.get("name")
                    )
                    bundle["issues_prs"].append(
                        {
                            "snapshot_date": SNAPSHOT_DATE,
                            "repo_name": name,
                            "number": num,
                            "item_type": "pr" if is_pr else "issue",
                            "state": str(it.get("state") or "open"),
                            "is_merged": False,
                            "title": str(it.get("title") or "")[:300],
                            "labels_csv": ",".join(labels),
                            "created_at": it.get("created_at"),
                            "updated_at": it.get("updated_at"),
                            "closed_at": it.get("closed_at"),
                            "merged_at": None,
                            "html_url": it.get("html_url") or "",
                            "ingested_at": INGESTED_AT,
                        }
                    )

        # 3) Recently closed/merged PRs (last 35 days)
        if pushed_dt and pushed_dt >= cutoff_35d:
            prs_data = _github_get_optional(
                f"https://api.github.com/repos/{full_name}/pulls",
                headers=headers,
                params={"state": "closed", "sort": "updated", "direction": "desc", "per_page": 30},
            )
            if isinstance(prs_data, list):
                for pr in prs_data:
                    num = int(pr.get("number") or 0)
                    if not num or num in seen_numbers:
                        continue
                    upd_dt = _parse_iso_utc(pr.get("updated_at"))
                    if upd_dt and upd_dt < cutoff_35d:
                        continue
                    labels = sorted(
                        str(lb.get("name"))
                        for lb in (pr.get("labels") or [])
                        if isinstance(lb, dict) and lb.get("name")
                    )
                    merged_at = pr.get("merged_at")
                    bundle["issues_prs"].append(
                        {
                            "snapshot_date": SNAPSHOT_DATE,
                            "repo_name": name,
                            "number": num,
                            "item_type": "pr",
                            "state": str(pr.get("state") or "closed"),
                            "is_merged": bool(merged_at),
                            "title": str(pr.get("title") or "")[:300],
                            "labels_csv": ",".join(labels),
                            "created_at": pr.get("created_at"),
                            "updated_at": pr.get("updated_at"),
                            "closed_at": pr.get("closed_at"),
                            "merged_at": merged_at,
                            "html_url": pr.get("html_url") or "",
                            "ingested_at": INGESTED_AT,
                        }
                    )

        # 4) GitHub Actions workflow runs (last 30 runs for repos active within 90 days)
        if pushed_dt and pushed_dt >= cutoff_90d:
            runs_resp = _github_get_optional(
                f"https://api.github.com/repos/{full_name}/actions/runs",
                headers=headers,
                params={"per_page": 30},
            )
            runs = (runs_resp or {}).get("workflow_runs") if isinstance(runs_resp, dict) else None
            if isinstance(runs, list):
                for run in runs:
                    run_id = run.get("id")
                    if not run_id:
                        continue
                    started_dt = _parse_iso_utc(run.get("run_started_at") or run.get("created_at"))
                    updated_dt = _parse_iso_utc(run.get("updated_at"))
                    dur = 0.0
                    if started_dt and updated_dt:
                        dur = max(0.0, (updated_dt - started_dt).total_seconds())
                    bundle["workflow_runs"].append(
                        {
                            "run_id": int(run_id),
                            "repo_name": name,
                            "workflow_name": str(run.get("name") or ""),
                            "event": str(run.get("event") or ""),
                            "status": str(run.get("status") or ""),
                            "conclusion": str(run.get("conclusion") or ""),
                            "head_branch": str(run.get("head_branch") or ""),
                            "created_at": run.get("created_at"),
                            "updated_at": run.get("updated_at"),
                            "run_started_at": run.get("run_started_at"),
                            "duration_sec": round(dur, 2),
                            "html_url": run.get("html_url") or "",
                            "ingested_at": INGESTED_AT,
                        }
                    )

        # 5) Traffic Views & Clones (public repos; gracefully skipped if token lacks Administration:Read)
        if not is_private:
            views_resp = _github_get_optional(f"https://api.github.com/repos/{full_name}/traffic/views", headers=headers)
            clones_resp = _github_get_optional(f"https://api.github.com/repos/{full_name}/traffic/clones", headers=headers)
            by_date: dict[str, dict[str, int]] = {}
            if isinstance(views_resp, dict):
                for row in views_resp.get("views") or []:
                    d = str(row.get("timestamp") or "")[:10]
                    if d:
                        rec = by_date.setdefault(d, {"vc": 0, "vu": 0, "cc": 0, "cu": 0})
                        rec["vc"] = int(row.get("count") or 0)
                        rec["vu"] = int(row.get("uniques") or 0)
            if isinstance(clones_resp, dict):
                for row in clones_resp.get("clones") or []:
                    d = str(row.get("timestamp") or "")[:10]
                    if d:
                        rec = by_date.setdefault(d, {"vc": 0, "vu": 0, "cc": 0, "cu": 0})
                        rec["cc"] = int(row.get("count") or 0)
                        rec["cu"] = int(row.get("uniques") or 0)
            for mdate, vals in sorted(by_date.items()):
                bundle["traffic_daily"].append(
                    {
                        "repo_name": name,
                        "metric_date": mdate,
                        "views_count": vals["vc"],
                        "views_uniques": vals["vu"],
                        "clones_count": vals["cc"],
                        "clones_uniques": vals["cu"],
                        "ingested_at": INGESTED_AT,
                    }
                )

    # 6) Dependabot alerts: 1 GraphQL discovery call -> REST pagination ONLY for non-excluded repos with open alerts
    try:
        gql_query = """
        query($cursor: String) {
          viewer {
            repositories(first: 100, after: $cursor, ownerAffiliations: OWNER, isFork: false) {
              pageInfo { hasNextPage endCursor }
              nodes {
                name
                isArchived
                hasVulnerabilityAlertsEnabled
                vulnerabilityAlerts(first: 1, states: OPEN) { totalCount }
              }
            }
          }
        }
        """
        repos_with_alerts: list[str] = []
        cursor: str | None = None
        for _ in range(5):
            gql_resp = post_json(
                "https://api.github.com/graphql",
                {"query": gql_query, "variables": {"cursor": cursor}},
                headers={**headers, "Content-Type": "application/json"},
            )
            repo_conn = ((gql_resp or {}).get("data") or {}).get("viewer", {}).get("repositories") or {}
            for node in repo_conn.get("nodes") or []:
                rname = str(node.get("name") or "")
                if not rname or rname.lower() in excluded or node.get("isArchived"):
                    continue
                if not node.get("hasVulnerabilityAlertsEnabled"):
                    continue
                cnt = int(((node.get("vulnerabilityAlerts") or {}).get("totalCount")) or 0)
                if cnt > 0:
                    repos_with_alerts.append(rname)
            page_info = repo_conn.get("pageInfo") or {}
            if page_info.get("hasNextPage") and page_info.get("endCursor"):
                cursor = str(page_info["endCursor"])
            else:
                break

        for rname in repos_with_alerts:
            full_name = f"{owner}/{rname}"
            next_url: str | None = f"https://api.github.com/repos/{full_name}/dependabot/alerts"
            next_params: dict[str, Any] | None = {"state": "open", "per_page": 100}
            for _ in range(10):
                if not next_url:
                    break
                resp = _request_with_retry(
                    "GET",
                    next_url,
                    headers=headers,
                    params=next_params,
                    )
                if resp.status_code in (403, 404, 422):
                    break
                resp.raise_for_status()
                alerts = resp.json()
                if not isinstance(alerts, list) or not alerts:
                    break
                next_url = (resp.links or {}).get("next", {}).get("url")
                next_params = None
                for a in alerts:
                    num = a.get("number")
                    if num is None:
                        continue
                    adv = a.get("security_advisory") or {}
                    vuln = a.get("security_vulnerability") or {}
                    pkg = vuln.get("package") or (a.get("dependency") or {}).get("package") or {}
                    dep = a.get("dependency") or {}
                    cvss = (adv.get("cvss") or {}).get("score")
                    sev_raw = str(vuln.get("severity") or adv.get("severity") or "low").lower()
                    if sev_raw == "moderate":
                        sev_raw = "medium"
                    fpv = (vuln.get("first_patched_version") or {}).get("identifier") or ""
                    bundle["dependabot_alerts"].append(
                        {
                            "snapshot_date": SNAPSHOT_DATE,
                            "repo_name": rname,
                            "alert_number": int(num),
                            "state": str(a.get("state") or "open").lower(),
                            "severity": sev_raw,
                            "cvss_score": float(cvss) if cvss is not None else None,
                            "ghsa_id": str(adv.get("ghsa_id") or ""),
                            "cve_id": str(adv.get("cve_id") or ""),
                            "package_ecosystem": str(pkg.get("ecosystem") or "").lower(),
                            "package_name": str(pkg.get("name") or ""),
                            "manifest_path": str(dep.get("manifest_path") or ""),
                            "vulnerable_version_range": str(vuln.get("vulnerable_version_range") or ""),
                            "first_patched_version": str(fpv),
                            "summary": str(adv.get("summary") or "")[:240],
                            "html_url": str(a.get("html_url") or ""),
                            "created_at": a.get("created_at"),
                            "updated_at": a.get("updated_at"),
                            "ingested_at": INGESTED_AT,
                        }
                    )
    except Exception as exc:
        print(f"WARN: Dependabot alert collection skipped: {exc}")

    _GITHUB_BUNDLE_CACHE = bundle
    return bundle


@dlt.resource(name="github_repos", write_disposition="merge", primary_key=["snapshot_date", "repo_name"])
def github_repos():
    for row in _load_github_bundle()["repos"]:
        yield row


@dlt.resource(name="github_commits", write_disposition="merge", primary_key=["repo_name", "sha"])
def github_commits():
    for row in _load_github_bundle()["commits"]:
        yield row


@dlt.resource(name="github_issues_prs", write_disposition="merge", primary_key=["snapshot_date", "repo_name", "number"])
def github_issues_prs():
    for row in _load_github_bundle()["issues_prs"]:
        yield row


@dlt.resource(name="github_workflow_runs", write_disposition="merge", primary_key=["run_id"])
def github_workflow_runs():
    for row in _load_github_bundle()["workflow_runs"]:
        yield row


@dlt.resource(name="github_traffic_daily", write_disposition="merge", primary_key=["repo_name", "metric_date"])
def github_traffic_daily():
    for row in _load_github_bundle()["traffic_daily"]:
        yield row


@dlt.resource(name="github_dependabot_alerts", write_disposition="merge", primary_key=["snapshot_date", "repo_name", "alert_number"])
def github_dependabot_alerts():
    for row in _load_github_bundle()["dependabot_alerts"]:
        yield row


def normalize_cve_ids(raw_ids: Iterable[str | None]) -> list[str]:
    cleaned: set[str] = set()
    for item in raw_ids:
        if not item:
            continue
        candidate = str(item).strip().upper()
        if CVE_ID_RE.match(candidate):
            cleaned.add(candidate)
    return sorted(cleaned)


def fetch_cisa_kev_catalog(url: str = CISA_KEV_URL) -> list[dict[str, Any]]:
    try:
        data = get_json(url, PUBLIC_FEED_HEADERS, timeout=30)
    except Exception as exc:
        print(f"WARN: CISA KEV fetch skipped: {exc}")
        return []
    if not isinstance(data, dict):
        print("WARN: CISA KEV payload was not a JSON object; skipping")
        return []
    catalog_version = str(data.get("catalogVersion") or "").strip() or None
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for v in data.get("vulnerabilities") or []:
        if not isinstance(v, dict):
            continue
        cve_id = str(v.get("cveID") or "").strip().upper()
        if not cve_id or not CVE_ID_RE.match(cve_id) or cve_id in seen:
            continue
        seen.add(cve_id)
        rows.append(
            {
                "cve_id": cve_id,
                "vendor_project": str(v.get("vendorProject") or "").strip() or None,
                "product": str(v.get("product") or "").strip() or None,
                "vulnerability_name": str(v.get("vulnerabilityName") or "").strip()[:300] or None,
                "date_added": str(v.get("dateAdded") or "").strip() or None,
                "due_date": str(v.get("dueDate") or "").strip() or None,
                "known_ransomware_campaign_use": str(v.get("knownRansomwareCampaignUse") or "").strip() or None,
                "catalog_version": catalog_version,
                "ingested_at": INGESTED_AT,
            }
        )
    return rows


def fetch_epss_scores(
    cve_ids: Iterable[str | None],
    url: str = FIRST_EPSS_URL,
    batch_size: int = EPSS_BATCH_SIZE,
) -> list[dict[str, Any]]:
    normalized = normalize_cve_ids(cve_ids)
    if not normalized:
        return []
    size = max(1, int(batch_size))
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    total_batches = (len(normalized) + size - 1) // size
    for idx in range(total_batches):
        batch = normalized[idx * size : (idx + 1) * size]
        try:
            data = get_json(url, PUBLIC_FEED_HEADERS, params={"cve": ",".join(batch)}, timeout=30)
        except Exception as exc:
            print(f"WARN: FIRST EPSS batch {idx + 1}/{total_batches} skipped: {exc}")
            continue
        if not isinstance(data, dict):
            print(f"WARN: FIRST EPSS batch {idx + 1}/{total_batches} payload invalid; skipping")
            continue
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            cve = str(item.get("cve") or "").strip().upper()
            if not cve or not CVE_ID_RE.match(cve) or cve in seen:
                continue
            try:
                epss_prob = float(item["epss"]) if item.get("epss") is not None else None
            except (TypeError, ValueError):
                epss_prob = None
            try:
                epss_pct = float(item["percentile"]) if item.get("percentile") is not None else None
            except (TypeError, ValueError):
                epss_pct = None
            seen.add(cve)
            rows.append(
                {
                    "snapshot_date": SNAPSHOT_DATE,
                    "cve": cve,
                    "epss_probability": epss_prob,
                    "epss_percentile": epss_pct,
                    "model_date": str(item.get("date") or "").strip() or None,
                    "ingested_at": INGESTED_AT,
                }
            )
    return rows


def _collect_observed_cves() -> list[str]:
    candidates: list[str | None] = []
    for row in _load_fleet_vulnerabilities():
        candidates.append(row.get("cve"))
    try:
        for row in _load_github_bundle().get("dependabot_alerts") or []:
            candidates.append(row.get("cve_id"))
    except Exception as exc:
        print(f"WARN: Dependabot CVE collection for EPSS skipped: {exc}")
    return normalize_cve_ids(candidates)


@dlt.resource(name="cisa_kev_catalog", write_disposition="merge", primary_key=["cve_id"])
def cisa_kev_catalog():
    for row in fetch_cisa_kev_catalog():
        yield row


@dlt.resource(
    name="epss_scores",
    write_disposition="merge",
    primary_key=["snapshot_date", "cve"],
    columns={
        "epss_probability": {"data_type": "double", "nullable": True},
        "epss_percentile": {"data_type": "double", "nullable": True},
    },
)
def epss_scores():
    for row in fetch_epss_scores(_collect_observed_cves()):
        yield row


def main() -> None:
    dsn = (
        f"postgresql://{env_req('PGUSER')}:{env_req('PGPASSWORD')}"
        f"@{os.environ.get('PGHOST', 'infra-dwh-postgres')}:{os.environ.get('PGPORT', '5432')}"
        f"/{os.environ.get('PGDATABASE', 'infra_dwh')}"
    )
    pipeline = dlt.pipeline(
        pipeline_name="infra_dwh",
        destination=dlt.destinations.postgres(credentials=dsn),
        dataset_name="raw",
        pipelines_dir="/tmp/dlt",
    )
    info = pipeline.run(
        [
            authentik_users(),
            authentik_authenticators(),
            authentik_events(),
            netbox_devices(),
            fleet_hosts(),
            fleet_vulnerabilities(),
            fleet_vulnerable_software(),
            zabbix_hosts(),
            zabbix_problems(),
            backup_runs(),
            fileserver_backup_runs(),
            repolica_runs(),
            repolica_repo_states(),
            opencode_job_runs(),
            dwh_pipeline_runs(),
            n8n_workflows(),
            n8n_executions(),
            github_repos(),
            github_commits(),
            github_issues_prs(),
            github_workflow_runs(),
            github_traffic_daily(),
            github_dependabot_alerts(),
            cisa_kev_catalog(),
            epss_scores(),
        ]
    )
    info.raise_on_failed_jobs()
    ensure_empty_raw_tables(dsn)

    with psycopg2.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'raw'
                  AND table_name NOT LIKE '_dlt_%'
                ORDER BY table_name
                """
            )
            tables = [r[0] for r in cur.fetchall()]
            counts = {}
            for t in tables:
                cur.execute(f"SELECT COUNT(*) FROM raw.{t}")
                counts[t] = cur.fetchone()[0]

    print("INGEST_SUMMARY_JSON=" + json.dumps({"snapshot_date": SNAPSHOT_DATE, "row_counts": counts}))


if __name__ == "__main__":
    main()
