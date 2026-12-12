#!/usr/bin/env python3
"""Idempotently configure the main Zabbix 8.0 Home Infra Overview dashboard (dashboardid=1)."""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import subprocess
import time
import urllib.request
from pathlib import Path

ZABBIX_API_URL = "https://zabbix.home.example.com/api_jsonrpc.php"
TEMP_TOKEN_NAME = "tmp-configure-dashboard"
TARGET_DASHBOARD_ID = "1"
DASHBOARD_NAME = "Home Infra Overview"
BACKUP_PATH = Path("/home/infra-admin/.local/state/home-infra/zabbix-dashboard-1-original.json")

# Zabbix 8.0 widget field types
F_INT = 0
F_STR = 1
F_GROUP = 2
F_HOST = 3
F_ITEM = 4


def f_int(name: str, value: int) -> dict:
    return {"type": F_INT, "name": name, "value": value}


def f_str(name: str, value: str) -> dict:
    return {"type": F_STR, "name": name, "value": value}


def f_group(name: str, value: str) -> dict:
    return {"type": F_GROUP, "name": name, "value": value}


def f_host(name: str, value: str) -> dict:
    return {"type": F_HOST, "name": name, "value": value}


def f_item(name: str, value: str) -> dict:
    return {"type": F_ITEM, "name": name, "value": value}


def psql(sql: str) -> str:
    proc = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "zabbix-postgres",
            "psql",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "zabbix",
            "-d",
            "zabbix",
            "-tAc",
            sql,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def sql_str(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def create_temp_token() -> tuple[int, str]:
    psql(f"DELETE FROM token WHERE name = {sql_str(TEMP_TOKEN_NAME)};")
    tokenid = int(psql("SELECT COALESCE(MAX(tokenid), 0) + 1 FROM token;"))
    admin_userid = int(psql("SELECT userid FROM users WHERE username = 'Admin';"))
    plaintext = secrets.token_hex(32)
    digest = hashlib.sha512(plaintext.encode("utf-8")).hexdigest()
    now = int(time.time())
    expires = now + 120
    psql(
        f"INSERT INTO token (tokenid, name, description, userid, token, lastaccess, status, expires_at, created_at, creator_userid) "
        f"VALUES ({tokenid}, {sql_str(TEMP_TOKEN_NAME)}, 'ephemeral dashboard setup token', {admin_userid}, "
        f"{sql_str(digest)}, 0, 0, {expires}, {now}, {admin_userid});"
    )
    return tokenid, plaintext


def delete_temp_token(tokenid: int) -> None:
    psql(f"DELETE FROM token WHERE tokenid = {tokenid};")


def zabbix_rpc(token: str, method: str, params: dict) -> object:
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode("utf-8")
    req = urllib.request.Request(
        ZABBIX_API_URL,
        data=body,
        headers={
            "Content-Type": "application/json-rpc",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        raise RuntimeError(f"Zabbix API error on {method}: {data['error']}")
    return data["result"]


def w_gauge(
    name: str,
    x: int,
    y: int,
    width: int,
    height: int,
    itemid: str,
    thresholds: list[tuple[str, str]],
    *,
    min_val: str = "0",
    max_val: str = "100",
    description: str = "",
) -> dict:
    fields = [
        f_item("itemid.0", itemid),
        f_str("min", min_val),
        f_str("max", max_val),
        f_int("show.0", 2),  # Value
        f_int("show.1", 3),  # Value arc
        f_int("show.2", 4),  # Needle
        f_int("show.3", 5),  # Scale
        f_int("value_arc_size", 26),
        f_int("value_size", 24),
        f_int("value_bold", 1),
        f_int("units_size", 18),
        f_int("units_bold", 1),
        f_int("scale_size", 11),
        f_int("th_show_arc", 1),
        f_int("th_show_labels", 1),
        f_int("th_arc_size", 8),
    ]
    if description:
        fields.append(f_int("show.4", 1))
        fields.append(f_str("description", description))
        fields.append(f_int("desc_size", 12))
    for idx, (thr, color) in enumerate(thresholds):
        fields.append(f_str(f"thresholds.{idx}.threshold", thr))
        fields.append(f_str(f"thresholds.{idx}.color", color))
    return {"type": "gauge", "name": name, "x": x, "y": y, "width": width, "height": height, "fields": fields}


def w_item_kpi(
    name: str,
    x: int,
    y: int,
    width: int,
    height: int,
    itemid: str,
    description: str,
    *,
    value_size: int = 34,
    units_show: int = 1,
    thresholds: list[tuple[str, str]] | None = None,
    decimal_places: int | None = None,
) -> dict:
    fields = [
        f_item("itemid.0", itemid),
        f_int("show.0", 1),  # Description
        f_int("show.1", 2),  # Value
        f_str("description", description),
        f_int("desc_v_pos", 0),
        f_int("desc_size", 14),
        f_int("value_size", value_size),
        f_int("value_bold", 1),
        f_int("units_show", units_show),
        f_int("units_size", 22),
        f_int("units_bold", 1),
    ]
    if decimal_places is not None:
        fields.append(f_int("decimal_places", decimal_places))
    if thresholds:
        for idx, (thr, color) in enumerate(thresholds):
            fields.append(f_str(f"thresholds.{idx}.threshold", thr))
            fields.append(f_str(f"thresholds.{idx}.color", color))
    return {"type": "item", "name": name, "x": x, "y": y, "width": width, "height": height, "fields": fields}


def w_svggraph(
    name: str,
    x: int,
    y: int,
    width: int,
    height: int,
    datasets: list[dict],
    *,
    lefty_min: str | None = None,
    lefty_max: str | None = None,
    righty: int = 0,
    righty_min: str | None = None,
    legend_lines: int = 2,
    show_problems: int = 1,
    time_from: str | None = None,
    time_to: str | None = None,
) -> dict:
    fields: list[dict] = [
        f_int("legend", 1),
        f_int("legend_lines", legend_lines),
        f_int("righty", righty),
        f_int("show_problems", show_problems),
    ]
    if time_from and time_to:
        fields.append(f_str("time_period.from", time_from))
        fields.append(f_str("time_period.to", time_to))
    if lefty_min is not None:
        fields.append(f_str("lefty_min", lefty_min))
    if lefty_max is not None:
        fields.append(f_str("lefty_max", lefty_max))
    if righty and righty_min is not None:
        fields.append(f_str("righty_min", righty_min))

    for ds_idx, ds in enumerate(datasets):
        fields.append(f_int(f"ds.{ds_idx}.dataset_type", 0))  # DATASET_TYPE_SINGLE_ITEM
        for s_idx, (itemid, color) in enumerate(ds["series"]):
            fields.append(f_item(f"ds.{ds_idx}.itemids.{s_idx}", itemid))
            fields.append(f_str(f"ds.{ds_idx}.color.{s_idx}", color))
        fields.append(f_int(f"ds.{ds_idx}.width", ds.get("width", 2)))
        fields.append(f_int(f"ds.{ds_idx}.fill", ds.get("fill", 1)))
        fields.append(f_int(f"ds.{ds_idx}.transparency", ds.get("transparency", 5)))
        if ds.get("axisy", 0) == 1:
            fields.append(f_int(f"ds.{ds_idx}.axisy", 1))
    return {"type": "svggraph", "name": name, "x": x, "y": y, "width": width, "height": height, "fields": fields}


def validate_layout(pages: list[dict]) -> None:
    """Assert 72-column grid bounds and zero overlaps on every page."""
    for p_idx, page in enumerate(pages):
        occupied: dict[tuple[int, int], str] = {}
        for w in page["widgets"]:
            x, y, width, height = w["x"], w["y"], w["width"], w["height"]
            label = f"page[{p_idx}]({page['name']})/{w['name'] or w['type']}"
            if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > 72:
                raise ValueError(f"Out-of-bounds widget {label}: x={x}, y={y}, w={width}, h={height}")
            for gx in range(x, x + width):
                for gy in range(y, y + height):
                    if (gx, gy) in occupied:
                        raise ValueError(f"Overlap at ({gx},{gy}) between {occupied[(gx, gy)]} and {label}")
                    occupied[(gx, gy)] = label


def build_pages(
    host_ids: dict[str, str],
    group_ids: dict[str, str],
    item_ids: dict[tuple[str, str], str],
) -> list[dict]:
    def it(host: str, key: str) -> str:
        if (host, key) not in item_ids:
            raise KeyError(f"Missing Zabbix item: {host}:{key}")
        return item_ids[(host, key)]

    ubuntu = host_ids["ubuntu-desktop"]

    # ------------------------------------------------------------------
    # Page 1: Overview (instant health check for entire home infra)
    # ------------------------------------------------------------------
    page1_widgets = [
        # Row 0 (h=2): Top status strip (24 + 12 + 12 + 12 + 12 = 72)
        {
            "type": "problemsbysv",
            "name": "Problems by severity",
            "x": 0,
            "y": 0,
            "width": 24,
            "height": 2,
            "fields": [
                f_int("show_type", 1),  # Totals
                f_int("layout", 0),  # Horizontal
                f_int("show_timeline", 0),
            ],
        },
        w_item_kpi(
            "Docker Containers",
            24,
            0,
            12,
            2,
            it("ubuntu-desktop", "docker.containers.running"),
            "Running on ubuntu-desktop",
            value_size=38,
            units_show=0,
            thresholds=[("0", "FFCDD2"), ("1", "FFF9C4"), ("20", "DCEDC8")],
        ),
        w_item_kpi(
            "Host auditd",
            36,
            0,
            12,
            2,
            it("ubuntu-desktop", "audit.service.active"),
            "auditd daemon",
            value_size=34,
            units_show=0,
            thresholds=[("0", "FFCDD2"), ("1", "DCEDC8")],
        ),
        w_item_kpi(
            "Host Uptime",
            48,
            0,
            12,
            2,
            it("ubuntu-desktop", "system.uptime"),
            "ubuntu-desktop",
            value_size=24,
            units_show=1,
        ),
        {
            "type": "clock",
            "name": "JST",
            "x": 60,
            "y": 0,
            "width": 12,
            "height": 2,
            "fields": [
                f_int("clock_type", 1),
                f_int("show.0", 1),
                f_int("show.1", 2),
                f_int("show.2", 3),
                f_int("time_sec", 0),
                f_int("tzone_format", 1),
            ],
        },
        # Row 2 (h=3): Core resource gauges (18 * 4 = 72)
        w_gauge(
            "CPU (ubuntu-desktop)",
            0,
            2,
            18,
            3,
            it("ubuntu-desktop", "system.cpu.util"),
            [("0", "4CAF50"), ("60", "FFA726"), ("80", "EF5350")],
        ),
        w_gauge(
            "Memory (ubuntu-desktop)",
            18,
            2,
            18,
            3,
            it("ubuntu-desktop", "vm.memory.util"),
            [("0", "4CAF50"), ("70", "FFA726"), ("85", "EF5350")],
        ),
        w_gauge(
            "Disk / (ubuntu-desktop)",
            36,
            2,
            18,
            3,
            it("ubuntu-desktop", "vfs.fs.dependent.size[/,pused]"),
            [("0", "4CAF50"), ("70", "FFA726"), ("85", "EF5350")],
        ),
        w_gauge(
            "Disk /mnt/files",
            54,
            2,
            18,
            3,
            it("ubuntu-desktop", "vfs.fs.dependent.size[/mnt/files,pused]"),
            [("0", "4CAF50"), ("75", "FFA726"), ("88", "EF5350")],
        ),
        # Row 5 (h=5): Active Problems + Device Reachability (42 + 30 = 72)
        {
            "type": "problems",
            "name": "Active Problems",
            "x": 0,
            "y": 5,
            "width": 42,
            "height": 5,
            "fields": [
                f_int("show", 1),  # Recent problems
                f_int("show_lines", 12),
                f_int("show_timeline", 1),
                f_int("highlight_row", 1),
            ],
        },
        {
            "type": "tophosts",
            "name": "Network & Device Reachability",
            "x": 42,
            "y": 5,
            "width": 30,
            "height": 5,
            "fields": [
                f_group("groupids.0", group_ids["Home/Network"]),
                f_group("groupids.1", group_ids["Home/PC"]),
                f_str("columns.0.name", "Device"),
                f_int("columns.0.data", 2),  # Host name
                f_str("columns.1.name", "Ping"),
                f_int("columns.1.data", 1),
                f_str("columns.1.item", "ICMP ping"),
                f_int("columns.1.display", 1),
                f_str("columnsthresholds.1.threshold.0", "0"),
                f_str("columnsthresholds.1.color.0", "FFCDD2"),
                f_str("columnsthresholds.1.threshold.1", "1"),
                f_str("columnsthresholds.1.color.1", "C8E6C9"),
                f_str("columns.2.name", "RTT"),
                f_int("columns.2.data", 1),
                f_str("columns.2.item", "ICMP response time"),
                f_int("columns.2.display", 1),
                f_str("columns.3.name", "Loss"),
                f_int("columns.3.data", 1),
                f_str("columns.3.item", "ICMP loss"),
                f_int("columns.3.display", 1),
                f_str("columnsthresholds.3.threshold.0", "0"),
                f_str("columnsthresholds.3.color.0", "C8E6C9"),
                f_str("columnsthresholds.3.threshold.1", "10"),
                f_str("columnsthresholds.3.color.1", "FFE082"),
                f_str("columnsthresholds.3.threshold.2", "50"),
                f_str("columnsthresholds.3.color.2", "FFCDD2"),
                f_int("order_column", 1),
                f_int("order", 2),
                f_int("lines", 10),
            ],
        },
        # Row 10 (h=4): Backup Latest + Host Audit Latest + CPU & Mem Trend (24 + 24 + 24 = 72)
        {
            "type": "itemhistory",
            "name": "Backup Latest (B2 restic · 48h)",
            "x": 0,
            "y": 10,
            "width": 24,
            "height": 4,
            "fields": [
                f_int("layout", 1),  # Vertical
                f_int("show_lines", 1),
                f_int("show_timestamp", 1),
                f_str("time_period.from", "now-48h"),
                f_str("time_period.to", "now"),
                f_str("columns.0.name", "Phase 1 DB"),
                f_item("columns.0.itemid", it("ubuntu-desktop", "backup.phase1_db.message")),
                f_str("columns.1.name", "Fileserver"),
                f_item("columns.1.itemid", it("ubuntu-desktop", "backup.fileserver.message")),
            ],
        },
        {
            "type": "itemhistory",
            "name": "Host Audit (auditd 5m)",
            "x": 24,
            "y": 10,
            "width": 24,
            "height": 4,
            "fields": [
                f_int("layout", 1),  # Vertical
                f_int("show_lines", 1),
                f_int("show_timestamp", 1),
                f_str("columns.0.name", "Summary"),
                f_item("columns.0.itemid", it("ubuntu-desktop", "audit.events.summary")),
                f_str("columns.1.name", "Critical"),
                f_item("columns.1.itemid", it("ubuntu-desktop", "audit.events.critical")),
                f_str("columns.2.name", "sudo"),
                f_item("columns.2.itemid", it("ubuntu-desktop", "audit.events.sudo")),
            ],
        },
        w_svggraph(
            "CPU & Memory Trend (ubuntu-desktop)",
            48,
            10,
            24,
            4,
            [
                {
                    "series": [
                        (it("ubuntu-desktop", "system.cpu.util"), "1E88E5"),
                        (it("ubuntu-desktop", "vm.memory.util"), "43A047"),
                    ],
                    "width": 2,
                    "fill": 1,
                }
            ],
            lefty_min="0",
            lefty_max="100",
            legend_lines=2,
        ),
    ]

    # ------------------------------------------------------------------
    # Page 2: Server & Docker (ubuntu-desktop deep dive + 23 containers)
    # ------------------------------------------------------------------
    page2_widgets = [
        # Row 0 (h=4): CPU & Load / Memory & Swap
        w_svggraph(
            "CPU Utilization & Load Average",
            0,
            0,
            36,
            4,
            [
                {
                    "series": [(it("ubuntu-desktop", "system.cpu.util"), "1E88E5")],
                    "width": 2,
                    "fill": 2,
                    "axisy": 0,
                },
                {
                    "series": [
                        (it("ubuntu-desktop", "system.cpu.load[all,avg1]"), "FB8C00"),
                        (it("ubuntu-desktop", "system.cpu.load[all,avg5]"), "8E24AA"),
                    ],
                    "width": 2,
                    "fill": 0,
                    "axisy": 1,
                },
            ],
            lefty_min="0",
            lefty_max="100",
            righty=1,
            righty_min="0",
        ),
        w_svggraph(
            "Memory & Free Swap (%)",
            36,
            0,
            36,
            4,
            [
                {
                    "series": [
                        (it("ubuntu-desktop", "vm.memory.util"), "43A047"),
                        (it("ubuntu-desktop", "system.swap.size[,pfree]"), "00ACC1"),
                    ],
                    "width": 2,
                    "fill": 1,
                }
            ],
            lefty_min="0",
            lefty_max="100",
        ),
        # Row 4 (h=4): Network Traffic / Disk Usage
        w_svggraph(
            "Network Traffic (eno1 & tailscale0)",
            0,
            4,
            36,
            4,
            [
                {
                    "series": [
                        (it("ubuntu-desktop", 'net.if.get.in["eno1"]'), "1E88E5"),
                        (it("ubuntu-desktop", 'net.if.get.out["eno1"]'), "43A047"),
                        (it("ubuntu-desktop", 'net.if.get.in["tailscale0"]'), "FB8C00"),
                        (it("ubuntu-desktop", 'net.if.get.out["tailscale0"]'), "8E24AA"),
                    ],
                    "width": 2,
                    "fill": 0,
                }
            ],
            lefty_min="0",
            legend_lines=2,
        ),
        w_svggraph(
            "Disk Space Used (%)",
            36,
            4,
            36,
            4,
            [
                {
                    "series": [
                        (it("ubuntu-desktop", "vfs.fs.dependent.size[/,pused]"), "1E88E5"),
                        (it("ubuntu-desktop", "vfs.fs.dependent.size[/mnt/files,pused]"), "FB8C00"),
                    ],
                    "width": 2,
                    "fill": 1,
                }
            ],
            lefty_min="0",
            lefty_max="100",
        ),
        # Row 8 (h=6): Top Containers Memory & CPU
        {
            "type": "topitems",
            "name": "Top Containers by Memory",
            "x": 0,
            "y": 8,
            "width": 36,
            "height": 6,
            "fields": [
                f_host("hostids.0", ubuntu),
                f_int("layout", 1),  # Vertical
                f_int("show_column_header", 1),  # Horizontal
                f_str("columns.0.items.0", "Container *: Memory usage total"),
                f_int("columns.0.display", 3),  # Bar
                f_str("columns.0.base_color", "1E88E5"),
                f_int("item_ordering_limit", 15),
                f_int("host_ordering_limit", 5),
            ],
        },
        {
            "type": "topitems",
            "name": "Top Containers by CPU",
            "x": 36,
            "y": 8,
            "width": 36,
            "height": 6,
            "fields": [
                f_host("hostids.0", ubuntu),
                f_int("layout", 1),  # Vertical
                f_int("show_column_header", 1),  # Horizontal
                f_str("columns.0.items.0", "Container *: CPU percent usage"),
                f_int("columns.0.display", 3),  # Bar
                f_str("columns.0.base_color", "43A047"),
                f_int("item_ordering_limit", 15),
                f_int("host_ordering_limit", 5),
            ],
        },
        # Row 14 (h=5): Docker Containers Running Honeycomb
        {
            "type": "honeycomb",
            "name": "Docker Containers Status (Green = Running / Red = Stopped)",
            "x": 0,
            "y": 14,
            "width": 72,
            "height": 5,
            "fields": [
                f_host("hostids.0", ubuntu),
                f_str("items.0", "Container *: Running"),
                f_int("show.0", 1),  # Primary label only
                f_str("primary_label", '{{ITEM.NAME}.regsub("^Container /(.*): Running$", "\\1")}'),
                f_int("primary_label_bold", 1),
                f_str("thresholds.0.threshold", "0"),
                f_str("thresholds.0.color", "E57373"),
                f_str("thresholds.1.threshold", "1"),
                f_str("thresholds.1.color", "66BB6A"),
            ],
        },
    ]

    # ------------------------------------------------------------------
    # Page 3: Network, Backup & Security
    # ------------------------------------------------------------------
    page3_widgets = [
        # Row 0 (h=4): ICMP Latency & Loss
        w_svggraph(
            "ICMP Response Time (Router & Clients)",
            0,
            0,
            36,
            4,
            [
                {
                    "series": [
                        (it("archer-ax4800", "icmppingsec"), "1E88E5"),
                        (it("infra-admins-macbook-air", "icmppingsec"), "43A047"),
                        (it("workstation-01", "icmppingsec"), "FB8C00"),
                    ],
                    "width": 2,
                    "fill": 0,
                }
            ],
            lefty_min="0",
        ),
        w_svggraph(
            "ICMP Packet Loss (%)",
            36,
            0,
            36,
            4,
            [
                {
                    "series": [
                        (it("archer-ax4800", "icmppingloss"), "1E88E5"),
                        (it("infra-admins-macbook-air", "icmppingloss"), "43A047"),
                        (it("workstation-01", "icmppingloss"), "FB8C00"),
                    ],
                    "width": 2,
                    "fill": 0,
                }
            ],
            lefty_min="0",
            lefty_max="100",
        ),
        # Row 4 (h=2): Backup KPIs (18 * 4 = 72)
        w_item_kpi(
            "Phase 1 DB Backup",
            0,
            4,
            18,
            2,
            it("ubuntu-desktop", "backup.phase1_db.status"),
            "Daily 03:30 JST → B2",
            value_size=34,
            units_show=0,
            thresholds=[("0", "DCEDC8"), ("1", "FFCDD2")],
        ),
        w_item_kpi(
            "Phase 1 DB Dump Size",
            18,
            4,
            18,
            2,
            it("ubuntu-desktop", "backup.phase1_db.dump_bytes"),
            "Latest restic staging size",
            value_size=30,
            units_show=1,
            decimal_places=1,
        ),
        w_item_kpi(
            "Fileserver Backup",
            36,
            4,
            18,
            2,
            it("ubuntu-desktop", "backup.fileserver.status"),
            "Daily 03:45 JST → B2",
            value_size=34,
            units_show=0,
            thresholds=[("0", "DCEDC8"), ("1", "FFCDD2")],
        ),
        w_item_kpi(
            "Fileserver Source Size",
            54,
            4,
            18,
            2,
            it("ubuntu-desktop", "backup.fileserver.source_bytes"),
            "/mnt/files/important",
            value_size=30,
            units_show=1,
            decimal_places=1,
        ),
        # Row 6 (h=4): Audit Events & Backup Duration
        w_svggraph(
            "Host Audit Events (auditd 5m)",
            0,
            6,
            36,
            4,
            [
                {
                    "series": [
                        (it("ubuntu-desktop", "audit.events.critical"), "E53935"),
                        (it("ubuntu-desktop", "audit.events.sudo"), "FB8C00"),
                        (it("ubuntu-desktop", "audit.events.total"), "1E88E5"),
                    ],
                    "width": 2,
                    "fill": 1,
                }
            ],
            lefty_min="0",
        ),
        w_svggraph(
            "Backup Duration (s · 7d)",
            36,
            6,
            36,
            4,
            [
                {
                    "series": [
                        (it("ubuntu-desktop", "backup.phase1_db.duration_sec"), "1E88E5"),
                        (it("ubuntu-desktop", "backup.fileserver.duration_sec"), "43A047"),
                    ],
                    "width": 2,
                    "fill": 1,
                }
            ],
            lefty_min="0",
            time_from="now-7d",
            time_to="now",
        ),
        # Row 10 (h=5): Action Log + Host Availability + System Info
        {
            "type": "actionlog",
            "name": "Alert Delivery Log (Discord / n8n WF01)",
            "x": 0,
            "y": 10,
            "width": 44,
            "height": 5,
            "fields": [
                f_int("show_lines", 15),
            ],
        },
        {
            "type": "hostavail",
            "name": "Host Availability",
            "x": 44,
            "y": 10,
            "width": 28,
            "height": 2,
            "fields": [
                f_int("interface_type.0", 1),  # Zabbix agent
            ],
        },
        {
            "type": "systeminfo",
            "name": "Zabbix System Info",
            "x": 44,
            "y": 12,
            "width": 28,
            "height": 3,
            "fields": [],
        },
    ]

    pages = [
        {"name": "Overview", "widgets": page1_widgets},
        {"name": "Server & Docker", "widgets": page2_widgets},
        {"name": "Network, Backup & Security", "widgets": page3_widgets},
    ]
    validate_layout(pages)
    return pages


def ensure_valuemaps(token: str, ubuntu_hostid: str, item_ids: dict[tuple[str, str], str]) -> dict[str, str]:
    """Attach human-readable display value maps (Active/Down, OK/Failed) to ubuntu-desktop."""
    desired = [
        {
            "name": "Home Infra Service State",
            "mappings": [
                {"type": "0", "value": "1", "newvalue": "Active"},
                {"type": "0", "value": "0", "newvalue": "Down"},
            ],
            "keys": ["audit.service.active"],
        },
        {
            "name": "Home Infra Backup Result",
            "mappings": [
                {"type": "0", "value": "0", "newvalue": "OK"},
                {"type": "5", "newvalue": "Failed"},
            ],
            "keys": ["backup.phase1_db.status", "backup.fileserver.status"],
        },
    ]
    existing_vms = {
        vm["name"]: vm
        for vm in zabbix_rpc(
            token,
            "valuemap.get",
            {"hostids": [ubuntu_hostid], "output": ["valuemapid", "name"]},
        )
    }

    vm_ids: dict[str, str] = {}
    for spec in desired:
        if spec["name"] in existing_vms:
            vmid = existing_vms[spec["name"]]["valuemapid"]
            zabbix_rpc(
                token,
                "valuemap.update",
                {"valuemapid": vmid, "name": spec["name"], "mappings": spec["mappings"]},
            )
        else:
            res = zabbix_rpc(
                token,
                "valuemap.create",
                {"hostid": ubuntu_hostid, "name": spec["name"], "mappings": spec["mappings"]},
            )
            vmid = res["valuemapids"][0]
        vm_ids[spec["name"]] = vmid
        for key in spec["keys"]:
            itemid = item_ids[("ubuntu-desktop", key)]
            zabbix_rpc(token, "item.update", {"itemid": itemid, "valuemapid": vmid})

    return vm_ids


def main() -> None:
    parser = argparse.ArgumentParser(description="Configure Zabbix Home Infra Overview dashboard")
    parser.add_argument("--dry-run", action="store_true", help="Validate layout and item lookups without updating Zabbix")
    args = parser.parse_args()

    tokenid, token = create_temp_token()
    try:
        # 1. Backup original dashboardid=1 once if not already saved
        existing = zabbix_rpc(
            token,
            "dashboard.get",
            {
                "dashboardids": [TARGET_DASHBOARD_ID],
                "selectPages": "extend",
                "selectUsers": "extend",
                "selectUserGroups": "extend",
            },
        )
        if not existing:
            raise RuntimeError(f"Dashboard id={TARGET_DASHBOARD_ID} not found")

        if not BACKUP_PATH.exists():
            BACKUP_PATH.parent.mkdir(parents=True, exist_ok=True)
            BACKUP_PATH.write_text(json.dumps(existing[0], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # 2. Resolve hosts, groups, and items dynamically
        hosts = zabbix_rpc(
            token,
            "host.get",
            {
                "filter": {"host": ["ubuntu-desktop", "archer-ax4800", "infra-admins-macbook-air", "workstation-01"]},
                "output": ["hostid", "host", "name"],
            },
        )
        host_ids = {h["host"]: h["hostid"] for h in hosts}
        for req_host in ("ubuntu-desktop", "archer-ax4800", "infra-admins-macbook-air", "workstation-01"):
            if req_host not in host_ids:
                raise RuntimeError(f"Required host not found: {req_host}")

        groups = zabbix_rpc(
            token,
            "hostgroup.get",
            {
                "filter": {"name": ["Home/Server", "Home/Network", "Home/PC"]},
                "output": ["groupid", "name"],
            },
        )
        group_ids = {g["name"]: g["groupid"] for g in groups}

        items = zabbix_rpc(
            token,
            "item.get",
            {
                "hostids": list(host_ids.values()),
                "output": ["itemid", "hostid", "key_"],
                "filter": {"status": "0"},
            },
        )
        hostid_to_name = {v: k for k, v in host_ids.items()}
        item_ids = {(hostid_to_name[i["hostid"]], i["key_"]): i["itemid"] for i in items}

        pages = build_pages(host_ids, group_ids, item_ids)

        summary = {
            "ok": True,
            "dry_run": args.dry_run,
            "dashboardid": TARGET_DASHBOARD_ID,
            "name": DASHBOARD_NAME,
            "pages": [{"name": p["name"], "widgets": len(p["widgets"])} for p in pages],
            "backup_path": str(BACKUP_PATH),
        }

        if not args.dry_run:
            summary["valuemaps"] = ensure_valuemaps(token, host_ids["ubuntu-desktop"], item_ids)
            zabbix_rpc(
                token,
                "dashboard.update",
                {
                    "dashboardid": TARGET_DASHBOARD_ID,
                    "name": DASHBOARD_NAME,
                    "private": 0,
                    "display_period": 60,
                    "auto_start": 0,
                    "pages": pages,
                },
            )

        print(json.dumps(summary, ensure_ascii=False, indent=2))
    finally:
        delete_temp_token(tokenid)


if __name__ == "__main__":
    main()
