#!/usr/bin/env python3
"""Unit tests for env_to_zabbix.py (offline, no pyserial or hardware required)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import env_to_zabbix as mod


class TestEnvToZabbix(unittest.TestCase):
    def test_parse_valid_line(self) -> None:
        self.assertEqual(mod.parse_sensor_line('{"ok":true,"temp_c":22.0,"humidity_pct":54.0}\n'), (22.0, 54.0))

    def test_parse_error_and_garbage_lines(self) -> None:
        self.assertIsNone(mod.parse_sensor_line('{"ok":false,"error":"dht_read_failed"}'))
        self.assertIsNone(mod.parse_sensor_line("boot noise"))
        self.assertIsNone(mod.parse_sensor_line("{broken json"))
        self.assertIsNone(mod.parse_sensor_line('{"ok":true,"temp_c":true,"humidity_pct":50}'))

    def test_parse_out_of_range_rejected(self) -> None:
        self.assertIsNone(mod.parse_sensor_line('{"ok":true,"temp_c":99.0,"humidity_pct":50.0}'))
        self.assertIsNone(mod.parse_sensor_line('{"ok":true,"temp_c":22.0,"humidity_pct":150.0}'))
        self.assertIsNone(mod.parse_sensor_line('{"ok":true,"temp_c":-20.0,"humidity_pct":50.0}'))

    def test_aggregate_samples_median(self) -> None:
        self.assertEqual(mod.aggregate_samples([(22.0, 54.0), (22.2, 55.0), (22.1, 54.0)]), (22.1, 54.0))
        with self.assertRaises(ValueError):
            mod.aggregate_samples([])

    def test_compute_infra_level(self) -> None:
        self.assertEqual(mod.compute_infra_level(0, 0, "ok"), 0)
        self.assertEqual(mod.compute_infra_level(1, 2, "ok"), 1)
        self.assertEqual(mod.compute_infra_level(1, 3, "ok"), 2)
        self.assertEqual(mod.compute_infra_level(0, 0, "failed"), 2)

    def test_is_led_night_mode(self) -> None:
        jst = timezone(timedelta(hours=9))
        self.assertFalse(mod.is_led_night_mode(datetime(1999, 1, 1, 23, 59, tzinfo=jst), 0, 6))
        self.assertTrue(mod.is_led_night_mode(datetime(1999, 1, 2, 0, 0, tzinfo=jst), 0, 6))
        self.assertTrue(mod.is_led_night_mode(datetime(1999, 1, 2, 5, 59, tzinfo=jst), 0, 6))
        self.assertFalse(mod.is_led_night_mode(datetime(1999, 1, 2, 6, 0, tzinfo=jst), 0, 6))
        # Wrap-around window (e.g. 23:00-06:00) and disabled window (start == end)
        self.assertTrue(mod.is_led_night_mode(datetime(1999, 1, 1, 23, 30, tzinfo=jst), 23, 6))
        self.assertTrue(mod.is_led_night_mode(datetime(1999, 1, 2, 2, 0, tzinfo=jst), 23, 6))
        self.assertFalse(mod.is_led_night_mode(datetime(1999, 1, 2, 12, 0, tzinfo=jst), 23, 6))
        self.assertFalse(mod.is_led_night_mode(datetime(1999, 1, 2, 2, 0, tzinfo=jst), 0, 0))

    def test_build_sync_command(self) -> None:
        cmd = mod.build_sync_command(
            infra_level=0,
            docker_running=25,
            load_1m=0.25,
            mem_pct=38,
            uptime_label="4d",
            zabbix_problems=0,
            backup_status="ok",
            sync_hhmm="22:20",
            night_mode=True,
        )
        self.assertTrue(cmd.endswith("\n"))
        parts = cmd.strip().split("|")
        self.assertEqual(len(parts), 7)
        self.assertEqual(parts[0], "SYNC")
        self.assertEqual(parts[1], "0")
        self.assertEqual(parts[2], "DKR:25 LD:0.25")
        self.assertEqual(parts[3], "MEM:38% UP:4d")
        self.assertEqual(parts[4], "ZBX:0 B2:OK")
        self.assertEqual(parts[5], "SYNC 22:20 JST")
        self.assertEqual(parts[6], "1")
        for seg in parts[2:6]:
            self.assertLessEqual(len(seg), 16)

    def test_build_zabbix_payload_escapes_strings(self) -> None:
        payload = mod.build_zabbix_payload(
            {
                "env.room.temperature_c": 22.0,
                "env.sensor.status": 1,
                "env.sensor.message": 'OK "quoted"\nline2',
            },
            host="ubuntu-desktop",
        )
        lines = payload.strip().splitlines()
        self.assertEqual(lines[0], "ubuntu-desktop env.room.temperature_c 22.0")
        self.assertEqual(lines[1], "ubuntu-desktop env.sensor.status 1")
        self.assertEqual(lines[2], "ubuntu-desktop env.sensor.message \"OK 'quoted' line2\"")

    def test_build_dwh_insert_sql_ok_and_error(self) -> None:
        ok_sql = mod.build_dwh_insert_sql(
            recorded_at="1999-01-01T21:05:00+09:00",
            host="ubuntu-desktop",
            ok=True,
            temp_c=19.7,
            humidity_pct=59.0,
            samples=2,
            message="OK samples=2 temp=19.7C humidity=59.0%",
        )
        self.assertIn("INSERT INTO raw.room_env_readings", ok_sql)
        self.assertIn("true, 19.7, 59.0, 2", ok_sql)
        self.assertIn("ON CONFLICT (recorded_at) DO UPDATE", ok_sql)

        err_sql = mod.build_dwh_insert_sql(
            recorded_at="1999-01-01T21:10:00+09:00",
            host="ubuntu-desktop",
            ok=False,
            temp_c=None,
            humidity_pct=None,
            samples=0,
            message="ERROR: can't open\nport",
        )
        self.assertIn("false, NULL, NULL, 0", err_sql)
        self.assertIn("can''t open port", err_sql)

    def test_write_latest_state_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "latest.json"
            mod.write_latest_state(target, {"ok": True, "temp_c": 22.0, "humidity_pct": 54.0})
            data = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(data["temp_c"], 22.0)
            self.assertFalse(target.with_suffix(".json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
