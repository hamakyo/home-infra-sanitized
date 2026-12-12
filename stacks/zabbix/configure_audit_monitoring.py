#!/usr/bin/env python3
"""Idempotently register host auditd Zabbix Trapper items and triggers on ubuntu-desktop."""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import time
import urllib.request

ZABBIX_API_URL = "https://zabbix.home.example.com/api_jsonrpc.php"
TARGET_HOST = "ubuntu-desktop"
TEMP_TOKEN_NAME = "tmp-configure-audit-monitoring"

ITEMS = [
    {
        "name": "Host auditd service active",
        "key_": "audit.service.active",
        "type": 2,
        "value_type": 3,
        "units": "",
        "description": "1 = auditd active, 0 = inactive",
    },
    {
        "name": "Host auditd critical security events (5m)",
        "key_": "audit.events.critical",
        "type": 2,
        "value_type": 3,
        "units": "events",
        "description": "Count of high-risk auditd events (.env/gh/ssh/sudoers/passwd/priv_esc) in last 5m window",
    },
    {
        "name": "Host auditd sudo executions (5m)",
        "key_": "audit.events.sudo",
        "type": 2,
        "value_type": 3,
        "units": "events",
        "description": "Count of sudo executions by interactive users in last 5m window",
    },
    {
        "name": "Host auditd total tracked events (5m)",
        "key_": "audit.events.total",
        "type": 2,
        "value_type": 3,
        "units": "events",
        "description": "Total tracked auditd events in last 5m window",
    },
    {
        "name": "Host auditd event summary (5m)",
        "key_": "audit.events.summary",
        "type": 2,
        "value_type": 4,
        "units": "",
        "description": "Sanitized key=count summary of matched auditd events",
    },
]

TRIGGERS = [
    {
        "description": "auditd service is not running on ubuntu-desktop",
        "expression": f"last(/{TARGET_HOST}/audit.service.active)=0",
        "priority": 3,  # Average -> Discord + WF01 + WF04
        "comments": "Linux auditd daemon reported inactive on ubuntu-desktop.",
    },
    {
        "description": "High-risk host audit event detected on ubuntu-desktop",
        "expression": f"last(/{TARGET_HOST}/audit.events.critical)>0",
        "priority": 4,  # High -> Discord + WF01 + GitHub Issue
        "comments": "Write/attribute change to .env, gh hosts.yml, SSH config/authorized_keys, sudoers, or privilege escalation detected by auditd.",
    },
    {
        "description": "Unusual sudo execution burst on ubuntu-desktop",
        "expression": f"sum(/{TARGET_HOST}/audit.events.sudo,15m)>=10",
        "priority": 2,  # Warning -> Discord + WF01
        "comments": "10 or more sudo executions detected within 15 minutes on ubuntu-desktop.",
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
