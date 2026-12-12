#!/usr/bin/env python3
"""Unit tests for build_echo_status.py (sanitization, staleness, fallback, atomic write)."""

from __future__ import annotations

import datetime as dt
import json
import stat
import tempfile
import unittest
from pathlib import Path

from build_echo_status import JST, run_build, sanitize_infra_snapshot

SAMPLE_INFRA = {
    "schema_version": 1,
    "generated_at": "1999-12-06T16:35:00+09:00",
    "overall_status": "ok",
    "alerts": [],
    "links": {
        "zabbix": "https://zabbix.home.example.com",
        "auth": "https://auth.home.example.com",
    },
    "host": {
        "hostname": "ubuntu-desktop",
        "uptime_sec": 798824,
        "load_1m": 0.284,
        "memory": {"total_gib": 11.57, "available_gib": 6.92, "used_pct": 40.24},
        "disks": [
            {"mount": "/", "mounted": True, "used_pct": 41.12},
            {"mount": "/mnt/files", "mounted": True, "used_pct": 68.89},
            {"mount": "/secret/private", "mounted": True, "used_pct": 12.0},
        ],
        "containers": {
            "total": 22,
            "running": 22,
            "healthy": 19,
            "unhealthy": 0,
            "anomalies": [],
            "items": [
                {"name": "authentik-server", "state": "running", "health": "healthy"},
                {"name": "netbox", "state": "running", "health": "healthy"},
            ],
        },
    },
    "zabbix": {
        "status": "ok",
        "hosts_count": 5,
        "active_problems_count": 0,
        "problems": [],
        "hosts": [
            {"host": "laptop-01", "name": "macOS ノート PC"},
            {"host": "workstation-01", "name": "workstation-01 (Windows)"},
        ],
    },
    "jobs": [
        {
            "id": "backup_db",
            "label": "管理基盤 DB・設定 B2 バックアップ",
            "status": "ok",
            "started_at": "1999-12-06T01:30:00+09:00",
            "hours_ago": 13.12,
            "detail": "snapshot 2383978cad83 / 月次check: ok",
        },
        {
            "id": "backup_fileserver",
            "label": "ファイルサーバー重要データ B2 バックアップ",
            "status": "ok",
            "started_at": "1999-12-06T01:30:00+09:00",
            "hours_ago": 12.84,
            "detail": "snapshot 7775555fa1d4",
        },
        {
            "id": "repolica",
            "label": "Repolica Git 複製 (GitHub → GitLab)",
            "status": "ok",
            "started_at": "1999-12-06T01:30:00+09:00",
            "hours_ago": 12.58,
            "detail": "healthy 2/2",
        },
        {
            "id": "infra_dwh",
            "label": "Infra DWH・RAG 日次バッチ",
            "status": "ok",
            "started_at": "1999-12-06T01:30:00+09:00",
            "hours_ago": 5.71,
            "detail": "dbt PASS=67 WARN=0 FAIL=0",
        },
    ],
    "dwh": {
        "status": "ok",
        "vulnerabilities": [{"cve": "CVE-2026-124249", "hosts_count": 3}],
        "vulnerable_software": [{"software_name": "python3-pillow", "software_version": "10.2.0"}],
    },
}


class BuildEchoStatusTest(unittest.TestCase):
    def test_sanitization_strips_all_internal_details(self) -> None:
        now = dt.datetime(1999, 12, 6, 16, 40, 0, tzinfo=JST)
        result = sanitize_infra_snapshot(SAMPLE_INFRA, now=now)
        serialized = json.dumps(result, ensure_ascii=False)

        self.assertEqual(result["overall_status"], "ok")
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["host"]["uptime_days"], 9)
        self.assertEqual(result["host"]["load_1m"], 0.28)
        self.assertEqual(result["host"]["memory_used_pct"], 40.2)
        self.assertEqual(len(result["host"]["disks"]), 2)
        self.assertEqual(result["containers"]["running"], 22)
        self.assertEqual(result["zabbix"]["active_problems_count"], 0)
        self.assertEqual(len(result["jobs"]), 4)
        self.assertEqual(result["jobs"][0]["last_run_hhmm"], "01:30")

        forbidden_tokens = [
            "example.com",
            "https://",
            "http://",
            "ubuntu-desktop",
            "workstation-01",
            "laptop-01",
            "authentik-server",
            "netbox",
            "CVE-",
            "python3-pillow",
            "2383978cad83",
            "7775555fa1d4",
            "/mnt/files",
            "/secret/private",
        ]
        for token in forbidden_tokens:
            self.assertNotIn(token, serialized, f"Forbidden internal token leaked: {token}")

    def test_staleness_escalates_to_warn(self) -> None:
        now = dt.datetime(1999, 12, 6, 17, 10, 0, tzinfo=JST)
        result = sanitize_infra_snapshot(SAMPLE_INFRA, now=now)
        self.assertEqual(result["overall_status"], "warn")
        self.assertGreater(result["source_age_minutes"], 20.0)
        self.assertIn("監視データ更新遅延", result["alerts"])

    def test_active_problem_and_unhealthy_container(self) -> None:
        now = dt.datetime(1999, 12, 6, 16, 40, 0, tzinfo=JST)
        mutated = json.loads(json.dumps(SAMPLE_INFRA))
        mutated["overall_status"] = "error"
        mutated["zabbix"]["status"] = "warn"
        mutated["zabbix"]["active_problems_count"] = 1
        mutated["zabbix"]["problems"] = [
            {
                "severity": "4",
                "clock": "1999-12-06T16:12:00+09:00",
                "host": "ubuntu-desktop",
                "name": "High CPU on 100.64.0.10",
            }
        ]
        mutated["host"]["containers"]["unhealthy"] = 1
        mutated["host"]["containers"]["anomalies"] = [{"name": "secret-app"}]

        result = sanitize_infra_snapshot(mutated, now=now)
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertEqual(result["overall_status"], "error")
        self.assertEqual(result["zabbix"]["problems"], [{"severity_label": "重度", "since": "12/06 16:12"}])
        self.assertNotIn("100.64.0.10", serialized)
        self.assertNotIn("secret-app", serialized)
        self.assertIn("Zabbix 未解決障害 1 件", result["alerts"])
        self.assertIn("異常コンテナ 1 件", result["alerts"])

    def test_missing_source_produces_safe_error_payload(self) -> None:
        now = dt.datetime(1999, 12, 6, 16, 40, 0, tzinfo=JST)
        result = sanitize_infra_snapshot(None, now=now)
        self.assertEqual(result["overall_status"], "error")
        self.assertEqual(len(result["jobs"]), 4)
        self.assertIn("監視データの読み込みに失敗しました", result["alerts"])

    def test_run_build_atomic_write_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "infra.json"
            out = root / "state/data/status.json"
            src.write_text(json.dumps(SAMPLE_INFRA), encoding="utf-8")
            result = run_build(source=src, out=out)
            self.assertTrue(out.is_file())
            mode = stat.S_IMODE(out.stat().st_mode)
            self.assertEqual(mode, 0o644)
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["containers"]["total"], result["containers"]["total"])


if __name__ == "__main__":
    unittest.main()
