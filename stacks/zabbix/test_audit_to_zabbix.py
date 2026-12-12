#!/usr/bin/env python3
"""Unit tests for audit_to_zabbix.py (incremental reading, rotation, dedupe, key classification)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import audit_to_zabbix as mod


class TestAuditToZabbix(unittest.TestCase):
    def test_parse_classifies_and_deduplicates_event_id(self) -> None:
        lines = [
            'type=SYSCALL msg=audit(1796670000.123:401): arch=c000003e syscall=257 success=yes key="home_infra_env"',
            'type=PATH msg=audit(1796670000.123:401): item=0 name="/home/infra-admin/dev/home-infra/stacks/n8n/.env" key="home_infra_env"',
            'type=SYSCALL msg=audit(1796670001.500:402): arch=c000003e syscall=59 success=yes key="sudo_exec"',
            'type=SYSCALL msg=audit(1796670002.100:403): arch=c000003e syscall=59 success=yes key="ssh_config"',
            'type=SYSCALL msg=audit(1796670003.100:404): arch=c000003e syscall=59 success=yes key="untracked_noise"',
        ]
        res = mod.parse_audit_lines(lines)
        self.assertEqual(res["critical"], 2)
        self.assertEqual(res["sudo"], 1)
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["by_key"], {"home_infra_env": 1, "ssh_config": 1, "sudo_exec": 1})
        self.assertIn("home_infra_env=1", res["summary"])
        self.assertNotIn(".env", res["summary"])

    def test_incremental_read_skips_history_on_first_run_and_handles_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "audit.log"
            state = Path(td) / "state.json"

            # Initial pre-existing history should not replay on first run
            log.write_text('type=SYSCALL msg=audit(1.0:1): key="home_infra_env"\n', encoding="utf-8")
            first = mod.read_incremental(log, state)
            self.assertEqual(first, [])

            # Appended event is captured once
            with log.open("a", encoding="utf-8") as f:
                f.write('type=SYSCALL msg=audit(2.0:2): key="sudo_exec"\n')
            second = mod.read_incremental(log, state)
            self.assertEqual(len(second), 1)
            self.assertIn("sudo_exec", second[0])

            # Re-reading without changes returns empty
            third = mod.read_incremental(log, state)
            self.assertEqual(third, [])

            # Simulated log rotation (truncate/replace with new inode) reads from offset 0
            rotated = Path(td) / "audit.log.new"
            rotated.write_text('type=SYSCALL msg=audit(3.0:3): key="ssh_auth_keys"\n', encoding="utf-8")
            rotated.replace(log)
            fourth = mod.read_incremental(log, state)
            self.assertEqual(len(fourth), 1)
            self.assertIn("ssh_auth_keys", fourth[0])


if __name__ == "__main__":
    unittest.main()
