#!/usr/bin/env python3
"""Idempotently register Arduino DHT11 environment Zabbix Trapper items and triggers on ubuntu-desktop."""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import time
import urllib.request

ZABBIX_API_URL = "https://zabbix.home.example.com/api_jsonrpc.php"
TARGET_HOST = "ubuntu-desktop"
TEMP_TOKEN_NAME = "tmp-configure-env-monitoring"

ITEMS = [
    {
        "name": "Room temperature (Arduino DHT11)",
        "key_": "env.room.temperature_c",
        "type": 2,
        "value_type": 0,  # Numeric (float)
        "units": "°C",
        "description": "Ambient room temperature near ubuntu-desktop measured by ELEGOO UNO R3 + DHT11 over USB serial.",
    },
    {
        "name": "Room relative humidity (Arduino DHT11)",
        "key_": "env.room.humidity_pct",
        "type": 2,
        "value_type": 0,  # Numeric (float)
        "units": "%",
        "description": "Ambient room relative humidity near ubuntu-desktop measured by ELEGOO UNO R3 + DHT11 over USB serial.",
    },
    {
        "name": "Room environment sensor status (Arduino DHT11)",
        "key_": "env.sensor.status",
        "type": 2,
        "value_type": 3,  # Numeric (unsigned)
        "units": "",
        "description": "1 = read succeeded, 0 = read/device error",
    },
    {
        "name": "Room environment sensor last message",
        "key_": "env.sensor.message",
        "type": 2,
        "value_type": 4,  # Text
        "units": "",
        "description": "Last collector status or error message from env_to_zabbix.py",
    },
]

TRIGGERS = [
    {
        "description": "Room temperature is high on ubuntu-desktop (>= 32C)",
        "expression": f"min(/{TARGET_HOST}/env.room.temperature_c,15m)>=32",
        "priority": 2,  # Warning -> Discord + WF01
        "comments": "Sustained ambient temperature >= 32C for 15 minutes measured by Arduino DHT11.",
    },
    {
        "description": "Room temperature is critically high on ubuntu-desktop (>= 36C)",
        "expression": f"min(/{TARGET_HOST}/env.room.temperature_c,10m)>=36",
        "priority": 3,  # Average -> Discord + WF01 + WF04
        "comments": "Sustained ambient temperature >= 36C for 10 minutes measured by Arduino DHT11.",
    },
    {
        "description": "Room humidity is high on ubuntu-desktop (>= 80%)",
        "expression": f"min(/{TARGET_HOST}/env.room.humidity_pct,30m)>=80",
        "priority": 2,  # Warning -> Discord + WF01
        "comments": "Sustained ambient relative humidity >= 80% for 30 minutes measured by Arduino DHT11.",
    },
    {
        "description": "Room environment sensor (Arduino DHT11) read error or silent",
        "expression": f"last(/{TARGET_HOST}/env.sensor.status)=0 or nodata(/{TARGET_HOST}/env.sensor.status,30m)=1",
        "priority": 2,  # Warning -> Discord + WF01
        "comments": "Arduino UNO R3 + DHT11 reported a read/device error or stopped reporting for 30 minutes.",
    },
]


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
        f"VALUES ({tokenid}, {sql_str(TEMP_TOKEN_NAME)}, 'ephemeral setup token', {admin_userid}, "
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
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        raise RuntimeError(f"Zabbix API error on {method}: {data['error']}")
    return data["result"]


def main() -> None:
    tokenid, token = create_temp_token()
    try:
        hosts = zabbix_rpc(
            token,
            "host.get",
            {"filter": {"host": [TARGET_HOST]}, "output": ["hostid", "host"]},
        )
        if not hosts:
            raise RuntimeError(f"Host not found: {TARGET_HOST}")
        hostid = hosts[0]["hostid"]

        existing_items = zabbix_rpc(token, "item.get", {"hostids": [hostid], "output": ["itemid", "key_"]})
        by_key = {it["key_"]: it for it in existing_items}
        item_results = []
        for spec in ITEMS:
            if spec["key_"] in by_key:
                itemid = by_key[spec["key_"]]["itemid"]
                zabbix_rpc(token, "item.update", {"itemid": itemid, **spec, "status": 0})
                item_results.append((spec["key_"], "updated", itemid))
            else:
                res = zabbix_rpc(token, "item.create", {"hostid": hostid, **spec})
                item_results.append((spec["key_"], "created", res["itemids"][0]))

        existing_triggers = zabbix_rpc(
            token,
            "trigger.get",
            {"hostids": [hostid], "output": ["triggerid", "description"]},
        )
        by_desc = {t["description"]: t for t in existing_triggers}
        trigger_results = []
        for spec in TRIGGERS:
            if spec["description"] in by_desc:
                tid = by_desc[spec["description"]]["triggerid"]
                zabbix_rpc(token, "trigger.update", {"triggerid": tid, **spec, "status": 0})
                trigger_results.append((spec["description"], "updated", tid))
            else:
                res = zabbix_rpc(token, "trigger.create", spec)
                trigger_results.append((spec["description"], "created", res["triggerids"][0]))

        print(json.dumps({"ok": True, "items": item_results, "triggers": trigger_results}, ensure_ascii=False, indent=2))
    finally:
        delete_temp_token(tokenid)


if __name__ == "__main__":
    main()
