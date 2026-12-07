#!/usr/bin/env python3
"""Build sanitized, read-only status.json for the LAN-only Echo Show 5 dashboard.

Reads /home/infra-admin/.local/state/portal/site/infra.json (read-only) and projects
ONLY non-sensitive aggregate telemetry via a strict allowlist so no URLs, CVEs,
host/device names, container names, mount paths, snapshot hashes, or secrets
are ever exposed on the home LAN.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_SOURCE = Path.home() / ".local/state/portal/site/infra.json"
DEFAULT_STATE_DIR = Path.home() / ".local/state/echo-dashboard"
DEFAULT_OUT = DEFAULT_STATE_DIR / "data/status.json"
JST = dt.timezone(dt.timedelta(hours=9))
STALE_THRESHOLD_MINUTES = 20.0

DISK_LABELS: dict[str, str] = {
    "/": "システム SSD",
    "/mnt/files": "ファイル領域",
}

JOB_SPECS: list[tuple[str, str]] = [
    ("backup_db", "DB バックアップ"),
    ("backup_fileserver", "ファイル退避"),
    ("repolica", "Git 複製"),
    ("infra_dwh", "DWH・RAG"),
]

ALLOWED_STATUSES = {"ok", "warn", "error", "stale", "unknown"}

ALLOWED_SEVERITY_LABELS = {
    "0": "未分類",
    "1": "情報",
    "2": "警告",
    "3": "軽度",
    "4": "重度",
    "5": "致命的",
}

STATUS_RANK = {
    "ok": 0,
    "unknown": 1,
    "stale": 2,
    "warn": 2,
    "error": 3,
}


def parse_iso_dt(value: Any) -> dt.datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JST)
    return parsed.astimezone(JST)


def safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def safe_float(value: Any, digits: int = 1) -> float | None:
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def worst_status(*statuses: str) -> str:
    best = "ok"
    best_rank = 0
    for status in statuses:
        norm = status if status in STATUS_RANK else "unknown"
        if STATUS_RANK[norm] > best_rank:
            best = "warn" if norm == "stale" else norm
            best_rank = STATUS_RANK[norm]
    return best


def normalize_status(value: Any, default: str = "unknown") -> str:
    text = str(value or "").strip().lower()
    if text in ALLOWED_STATUSES:
        return text
    return default


def sanitize_infra_snapshot(
    source_data: dict[str, Any] | None,
    *,
    now: dt.datetime | None = None,
    stale_after_minutes: float = STALE_THRESHOLD_MINUTES,
) -> dict[str, Any]:
    current = (now or dt.datetime.now(JST)).astimezone(JST)
    generated_iso = current.isoformat(timespec="seconds")

    if not isinstance(source_data, dict):
        return {
            "schema_version": 1,
            "generated_at": generated_iso,
            "source_generated_at": None,
            "source_age_minutes": None,
            "overall_status": "error",
            "alerts": ["監視データの読み込みに失敗しました"],
            "host": {
                "uptime_days": None,
                "uptime_hours": None,
                "load_1m": None,
                "memory_used_pct": None,
                "disks": [],
            },
            "containers": {
                "total": 0,
                "running": 0,
                "healthy": 0,
                "unhealthy": 0,
                "anomalies_count": 0,
            },
            "zabbix": {
                "status": "unknown",
                "hosts_count": 0,
                "active_problems_count": 0,
                "problems": [],
            },
            "jobs": [
                {
                    "id": job_id,
                    "label": label,
                    "status": "unknown",
                    "hours_ago": None,
                    "last_run_hhmm": None,
                }
                for job_id, label in JOB_SPECS
            ],
        }

    source_dt = parse_iso_dt(source_data.get("generated_at"))
    source_generated_at = source_dt.isoformat(timespec="seconds") if source_dt else None
    source_age_minutes: float | None = None
    is_stale = False
    if source_dt is not None:
        age_min = max(0.0, (current - source_dt).total_seconds() / 60.0)
        source_age_minutes = round(age_min, 1)
        if age_min > stale_after_minutes:
            is_stale = True
    else:
        is_stale = True

    host_raw = source_data.get("host") if isinstance(source_data.get("host"), dict) else {}
    uptime_sec = safe_int(host_raw.get("uptime_sec"), default=-1)
    uptime_days = uptime_sec // 86400 if uptime_sec >= 0 else None
    uptime_hours = (uptime_sec % 86400) // 3600 if uptime_sec >= 0 else None

    mem_raw = host_raw.get("memory") if isinstance(host_raw.get("memory"), dict) else {}
    memory_used_pct = safe_float(mem_raw.get("used_pct"), 1)
    load_1m = safe_float(host_raw.get("load_1m"), 2)

    disks_out: list[dict[str, Any]] = []
    disks_raw = host_raw.get("disks") if isinstance(host_raw.get("disks"), list) else []
    disk_by_mount: dict[str, dict[str, Any]] = {}
    for item in disks_raw:
        if isinstance(item, dict) and isinstance(item.get("mount"), str):
            disk_by_mount[item["mount"]] = item
    for mount_key, label in DISK_LABELS.items():
        disk_item = disk_by_mount.get(mount_key)
        if disk_item is None:
            continue
        disks_out.append(
            {
                "label": label,
                "mounted": bool(disk_item.get("mounted", False)),
                "used_pct": safe_float(disk_item.get("used_pct"), 1),
            }
        )

    containers_raw = (
        host_raw.get("containers") if isinstance(host_raw.get("containers"), dict) else {}
    )
    anomalies_raw = containers_raw.get("anomalies")
    anomalies_count = len(anomalies_raw) if isinstance(anomalies_raw, list) else 0
    containers_out = {
        "total": safe_int(containers_raw.get("total"), 0),
        "running": safe_int(containers_raw.get("running"), 0),
        "healthy": safe_int(containers_raw.get("healthy"), 0),
        "unhealthy": safe_int(containers_raw.get("unhealthy"), 0),
        "anomalies_count": anomalies_count,
    }

    zabbix_raw = source_data.get("zabbix") if isinstance(source_data.get("zabbix"), dict) else {}
    zabbix_status = normalize_status(zabbix_raw.get("status"), default="unknown")
    active_problems_count = safe_int(zabbix_raw.get("active_problems_count"), 0)
    problems_out: list[dict[str, str]] = []
    problems_raw = zabbix_raw.get("problems") if isinstance(zabbix_raw.get("problems"), list) else []
    for prob in problems_raw[:2]:
        if not isinstance(prob, dict):
            continue
        sev_code = str(prob.get("severity", "0"))
        sev_label = ALLOWED_SEVERITY_LABELS.get(sev_code, "未分類")
        started_dt = parse_iso_dt(prob.get("clock") or prob.get("started_at"))
        since_str = started_dt.strftime("%m/%d %H:%M") if started_dt else ""
        problems_out.append(
            {
                "severity_label": sev_label,
                "since": since_str,
            }
        )

    zabbix_out = {
        "status": zabbix_status,
        "hosts_count": safe_int(zabbix_raw.get("hosts_count"), 0),
        "active_problems_count": active_problems_count,
        "problems": problems_out,
    }

    jobs_raw = source_data.get("jobs") if isinstance(source_data.get("jobs"), list) else []
    job_by_id: dict[str, dict[str, Any]] = {}
    for item in jobs_raw:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            job_by_id[item["id"]] = item

    jobs_out: list[dict[str, Any]] = []
    job_statuses: list[str] = []
    for job_id, label in JOB_SPECS:
        item = job_by_id.get(job_id)
        if item is None:
            jobs_out.append(
                {
                    "id": job_id,
                    "label": label,
                    "status": "unknown",
                    "hours_ago": None,
                    "last_run_hhmm": None,
                }
            )
            job_statuses.append("unknown")
            continue
        j_status = normalize_status(item.get("status"), default="unknown")
        started_dt = parse_iso_dt(item.get("started_at"))
        last_run_hhmm = started_dt.strftime("%H:%M") if started_dt else None
        jobs_out.append(
            {
                "id": job_id,
                "label": label,
                "status": j_status,
                "hours_ago": safe_float(item.get("hours_ago"), 1),
                "last_run_hhmm": last_run_hhmm,
            }
        )
        job_statuses.append(j_status)

    # Derive safe allowlisted alerts and overall status
    alerts: list[str] = []
    derived_statuses: list[str] = [normalize_status(source_data.get("overall_status"), default="unknown")]

    if active_problems_count > 0:
        alerts.append(f"Zabbix 未解決障害 {active_problems_count} 件")
        derived_statuses.append("error" if active_problems_count > 0 else "ok")

    if containers_out["unhealthy"] > 0 or containers_out["anomalies_count"] > 0:
        bad = max(containers_out["unhealthy"], containers_out["anomalies_count"])
        alerts.append(f"異常コンテナ {bad} 件")
        derived_statuses.append("error")
    elif containers_out["total"] > 0 and containers_out["running"] < containers_out["total"]:
        stopped = containers_out["total"] - containers_out["running"]
        alerts.append(f"停止コンテナ {stopped} 件")
        derived_statuses.append("warn")

    for d in disks_out:
        pct = d.get("used_pct")
        if not d.get("mounted"):
            alerts.append(f"{d['label']} 未マウント")
            derived_statuses.append("error")
        elif isinstance(pct, (int, float)) and pct >= 90.0:
            alerts.append(f"{d['label']} 残量低下 ({pct:.0f}%)")
            derived_statuses.append("error")
        elif isinstance(pct, (int, float)) and pct >= 85.0:
            alerts.append(f"{d['label']} 使用率高 ({pct:.0f}%)")
            derived_statuses.append("warn")

    if isinstance(memory_used_pct, (int, float)) and memory_used_pct >= 90.0:
        alerts.append(f"メモリ使用率高 ({memory_used_pct:.0f}%)")
        derived_statuses.append("warn")

    bad_jobs = [j["label"] for j in jobs_out if j["status"] not in ("ok",)]
    if bad_jobs:
        alerts.append(f"定期ジョブ要確認 ({len(bad_jobs)} 件)")
        derived_statuses.extend(job_statuses)

    if is_stale:
        alerts.append("監視データ更新遅延")
        derived_statuses.append("warn")

    overall_status = worst_status(*derived_statuses)

    return {
        "schema_version": 1,
        "generated_at": generated_iso,
        "source_generated_at": source_generated_at,
        "source_age_minutes": source_age_minutes,
        "overall_status": overall_status,
        "alerts": alerts[:3],
        "host": {
            "uptime_days": uptime_days,
            "uptime_hours": uptime_hours,
            "load_1m": load_1m,
            "memory_used_pct": memory_used_pct,
            "disks": disks_out,
        },
        "containers": containers_out,
        "zabbix": zabbix_out,
        "jobs": jobs_out,
    }


def atomic_write_json(dest: Path, payload: dict[str, Any]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def load_source_json(source_path: Path) -> dict[str, Any] | None:
    if not source_path.is_file():
        return None
    try:
        parsed = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def run_build(source: Path = DEFAULT_SOURCE, out: Path = DEFAULT_OUT) -> dict[str, Any]:
    out.parent.mkdir(parents=True, exist_ok=True)
    lock_path = out.parent.parent / "build.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        raw = load_source_json(source)
        sanitized = sanitize_infra_snapshot(raw)
        atomic_write_json(out, sanitized)
        return sanitized


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate sanitized read-only status.json for Echo Show 5 dashboard."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(os.environ.get("ECHO_SOURCE_INFRA_JSON", str(DEFAULT_SOURCE))),
        help="Path to portal infra.json",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(os.environ.get("ECHO_STATUS_OUT", str(DEFAULT_OUT))),
        help="Output path for sanitized status.json",
    )
    args = parser.parse_args()
    result = run_build(source=args.source, out=args.out)
    print(
        f"echo-dashboard status built: overall={result['overall_status']} "
        f"containers={result['containers']['running']}/{result['containers']['total']} "
        f"zabbix_problems={result['zabbix']['active_problems_count']} "
        f"source_age_min={result['source_age_minutes']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
