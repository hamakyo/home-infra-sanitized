#!/usr/bin/env python3
"""Unit tests for Zabbix Home Infra Overview dashboard builder."""

from __future__ import annotations

import unittest

import configure_dashboard as cd


class TestConfigureDashboard(unittest.TestCase):
    def test_build_pages_layout_and_overrides(self) -> None:
        host_ids = {
            "ubuntu-desktop": "10821",
            "archer-ax4800": "10818",
            "infra-admins-macbook-air": "10819",
            "workstation-01": "10820",
        }
        group_ids = {
            "Home/Server": "24",
            "Home/Network": "22",
            "Home/PC": "23",
        }
        keys = [
            ("ubuntu-desktop", "docker.containers.running"),
            ("ubuntu-desktop", "audit.service.active"),
            ("ubuntu-desktop", "system.uptime"),
            ("ubuntu-desktop", "system.cpu.util"),
            ("ubuntu-desktop", "vm.memory.util"),
            ("ubuntu-desktop", "vfs.fs.dependent.size[/,pused]"),
            ("ubuntu-desktop", "vfs.fs.dependent.size[/mnt/files,pused]"),
            ("ubuntu-desktop", "backup.phase1_db.message"),
            ("ubuntu-desktop", "backup.fileserver.message"),
            ("ubuntu-desktop", "audit.events.summary"),
            ("ubuntu-desktop", "audit.events.critical"),
            ("ubuntu-desktop", "audit.events.sudo"),
            ("ubuntu-desktop", "audit.events.total"),
            ("ubuntu-desktop", "system.cpu.load[all,avg1]"),
            ("ubuntu-desktop", "system.cpu.load[all,avg5]"),
            ("ubuntu-desktop", "system.swap.size[,pfree]"),
            ("ubuntu-desktop", 'net.if.get.in["eno1"]'),
            ("ubuntu-desktop", 'net.if.get.out["eno1"]'),
            ("ubuntu-desktop", 'net.if.get.in["tailscale0"]'),
            ("ubuntu-desktop", 'net.if.get.out["tailscale0"]'),
            ("ubuntu-desktop", "backup.phase1_db.status"),
            ("ubuntu-desktop", "backup.phase1_db.dump_bytes"),
            ("ubuntu-desktop", "backup.phase1_db.duration_sec"),
            ("ubuntu-desktop", "backup.fileserver.status"),
            ("ubuntu-desktop", "backup.fileserver.source_bytes"),
            ("ubuntu-desktop", "backup.fileserver.duration_sec"),
            ("archer-ax4800", "icmppingsec"),
            ("archer-ax4800", "icmppingloss"),
            ("infra-admins-macbook-air", "icmppingsec"),
            ("infra-admins-macbook-air", "icmppingloss"),
            ("workstation-01", "icmppingsec"),
            ("workstation-01", "icmppingloss"),
        ]
        item_ids = {pair: str(1000 + idx) for idx, pair in enumerate(keys)}

        pages = cd.build_pages(host_ids, group_ids, item_ids)
        self.assertEqual([p["name"] for p in pages], ["Overview", "Server & Docker", "Network, Backup & Security"])

        # Verify Backup Latest uses 48h time_period override
        backup_latest = next(w for w in pages[0]["widgets"] if w["name"].startswith("Backup Latest"))
        field_map = {f["name"]: f["value"] for f in backup_latest["fields"]}
        self.assertEqual(field_map["time_period.from"], "now-48h")
        self.assertEqual(field_map["time_period.to"], "now")

        # Verify Backup Duration uses 7d time_period override
        backup_dur = next(w for w in pages[2]["widgets"] if w["name"].startswith("Backup Duration"))
        dur_map = {f["name"]: f["value"] for f in backup_dur["fields"]}
        self.assertEqual(dur_map["time_period.from"], "now-7d")
        self.assertEqual(dur_map["time_period.to"], "now")

    def test_validate_layout_detects_overlap(self) -> None:
        bad_pages = [
            {
                "name": "Bad",
                "widgets": [
                    {"type": "clock", "name": "A", "x": 0, "y": 0, "width": 20, "height": 2},
                    {"type": "clock", "name": "B", "x": 19, "y": 1, "width": 20, "height": 2},
                ],
            }
        ]
        with self.assertRaises(ValueError):
            cd.validate_layout(bad_pages)


if __name__ == "__main__":
    unittest.main()
