#!/usr/bin/env python3
"""Idempotently connect Zabbix 8.0 real trigger alerts to n8n WF01.

Actions performed:
1. Read `N8N_WEBHOOK_TOKEN` from `stacks/n8n/.env` (host-only, never printed).
2. Create/update Zabbix Webhook media type `n8n WF01 Triage` (`type=4`) calling
   `https://n8n.home.example.com/webhook/zabbix-triage` for both Problem and
   Recovery events.
3. Attach `n8n WF01 Triage` media (Warning+, severity=60) to Zabbix `Admin`
   while preserving existing `Discord` media.
4. Pin existing action `Report problems to Zabbix administrators` explicitly to
   `Discord` so deterministic alerts stay isolated and do not double-fire.
5. Create/update dedicated trigger action `n8n WF01 AI Triage & GitHub Issue`
   (Host group != Home/PC, Severity >= Warning, Problem + Recovery) pinned to
   `n8n WF01 Triage`.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import time
import urllib.request
from pathlib import Path

STACK_DIR = Path(__file__).resolve().parent
N8N_ENV_FILE = STACK_DIR.parent / "n8n" / ".env"

ZABBIX_API_URL = "https://zabbix.home.example.com/api_jsonrpc.php"
ZABBIX_WEB_URL = "https://zabbix.home.example.com"
N8N_WEBHOOK_URL = "https://n8n.home.example.com/webhook/zabbix-triage"
TEMP_TOKEN_NAME = "tmp-configure-n8n-triage"

MEDIA_TYPE_NAME = "n8n WF01 Triage"
DISCORD_MEDIA_NAME = "Discord"
LEGACY_ACTION_NAME = "Report problems to Zabbix administrators"
N8N_ACTION_NAME = "n8n WF01 AI Triage & GitHub Issue"
EXCLUDED_HOSTGROUP_NAME = "Home/PC"
ADMIN_USERGROUP_NAME = "Zabbix administrators"

WEBHOOK_JS = """var params = JSON.parse(value);
if (!params.webhook_url) {
  throw 'Missing webhook_url';
}
if (!params.webhook_token) {
  throw 'Missing webhook_token';
}
var payload = {
  host: params.host || '',
  problem: params.problem || '',
  severity: params.severity || 'Warning',
  nseverity: params.nseverity || '',
  event_id: params.event_id || '',
  trigger_id: params.trigger_id || '',
  event_value: params.event_value || '1',
  event_status: params.event_status || '',
  event_time: params.event_time || '',
  recovery_time: params.recovery_time || '',
  opdata: params.opdata || '',
  zabbix_url: params.zabbix_url || 'https://zabbix.home.example.com',
  dry_run: String(params.dry_run || 'false').toLowerCase() === 'true'
};
var req = new HttpRequest();
req.addHeader('Content-Type: application/json');
req.addHeader('X-Webhook-Token: ' + params.webhook_token);
var resp = req.post(params.webhook_url, JSON.stringify(payload));
var code = req.getStatus();
if (code < 200 || code >= 300) {
  throw 'n8n WF01 webhook returned HTTP ' + code + ': ' + resp;
}
return resp || 'OK';
"""


def read_env_value(env_path: Path, key: str) -> str:
    if not env_path.exists():
        raise FileNotFoundError(f"Env file not found: {env_path}")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        if k.strip() == key:
            return v.strip().strip("'\"")
    raise RuntimeError(f"Key {key} not found in {env_path}")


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
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        raise RuntimeError(f"Zabbix API error on {method}: {data['error']}")
    return data["result"]


def main() -> None:
    webhook_token = read_env_value(N8N_ENV_FILE, "N8N_WEBHOOK_TOKEN")
    tokenid, token = create_temp_token()
    try:
        # 1. Resolve Discord media type, Admin user, Zabbix administrators group, Home/PC hostgroup
        media_types = zabbix_rpc(
            token,
            "mediatype.get",
            {"output": ["mediatypeid", "name", "type", "status"]},
        )
        mt_by_name = {m["name"]: m for m in media_types}
        if DISCORD_MEDIA_NAME not in mt_by_name:
            raise RuntimeError(f"Media type not found: {DISCORD_MEDIA_NAME}")
        discord_mt_id = mt_by_name[DISCORD_MEDIA_NAME]["mediatypeid"]

        hostgroups = zabbix_rpc(
            token,
            "hostgroup.get",
            {"filter": {"name": [EXCLUDED_HOSTGROUP_NAME]}, "output": ["groupid", "name"]},
        )
        if not hostgroups:
            raise RuntimeError(f"Host group not found: {EXCLUDED_HOSTGROUP_NAME}")
        home_pc_groupid = hostgroups[0]["groupid"]

        usrgroups = zabbix_rpc(
            token,
            "usergroup.get",
            {"filter": {"name": [ADMIN_USERGROUP_NAME]}, "output": ["usrgrpid", "name"]},
        )
        if not usrgroups:
            raise RuntimeError(f"User group not found: {ADMIN_USERGROUP_NAME}")
        admin_usrgrpid = usrgroups[0]["usrgrpid"]

        users = zabbix_rpc(
            token,
            "user.get",
            {
                "filter": {"username": ["Admin"]},
                "output": ["userid", "username"],
                "selectMedias": ["mediaid", "mediatypeid", "sendto", "active", "severity", "period"],
            },
        )
        if not users:
            raise RuntimeError("Admin user not found")
        admin_user = users[0]
        admin_userid = admin_user["userid"]

        # 2. Create or update n8n WF01 Triage media type
        mt_params = {
            "name": MEDIA_TYPE_NAME,
            "type": 4,  # Webhook
            "status": 0,  # Enabled
            "timeout": "60s",
            "maxsessions": 1,
            "maxattempts": 2,
            "attempt_interval": "15s",
            "process_tags": 0,
            "show_event_menu": 0,
            "description": "Triggers n8n WF01 (RAG + Sakura AI primary triage + GitHub Issue lifecycle + Discord).",
            "script": WEBHOOK_JS,
            "parameters": [
                {"name": "webhook_url", "value": "{ALERT.SENDTO}"},
                {"name": "webhook_token", "value": webhook_token},
                {"name": "host", "value": "{HOST.NAME}"},
                {"name": "problem", "value": "{EVENT.NAME}"},
                {"name": "severity", "value": "{EVENT.SEVERITY}"},
                {"name": "nseverity", "value": "{EVENT.NSEVERITY}"},
                {"name": "event_id", "value": "{EVENT.ID}"},
                {"name": "trigger_id", "value": "{TRIGGER.ID}"},
                {"name": "event_value", "value": "{EVENT.VALUE}"},
                {"name": "event_status", "value": "{EVENT.STATUS}"},
                {"name": "event_time", "value": "{EVENT.DATE} {EVENT.TIME}"},
                {"name": "recovery_time", "value": "{EVENT.RECOVERY.DATE} {EVENT.RECOVERY.TIME}"},
                {"name": "opdata", "value": "{EVENT.OPDATA}"},
                {"name": "zabbix_url", "value": ZABBIX_WEB_URL},
                {"name": "dry_run", "value": "false"},
            ],
            "message_templates": [
                {
                    "eventsource": 0,
                    "recovery": 0,
                    "subject": "Problem: {EVENT.NAME}",
                    "message": "Host: {HOST.NAME}\nProblem: {EVENT.NAME}\nSeverity: {EVENT.SEVERITY}\nEvent ID: {EVENT.ID}",
                },
                {
                    "eventsource": 0,
                    "recovery": 1,
                    "subject": "Resolved: {EVENT.NAME}",
                    "message": "Host: {HOST.NAME}\nResolved: {EVENT.NAME}\nDuration: {EVENT.DURATION}\nEvent ID: {EVENT.ID}",
                },
            ],
        }

        if MEDIA_TYPE_NAME in mt_by_name:
            n8n_mt_id = mt_by_name[MEDIA_TYPE_NAME]["mediatypeid"]
            zabbix_rpc(token, "mediatype.update", {"mediatypeid": n8n_mt_id, **mt_params})
            mt_action = "updated"
        else:
            res = zabbix_rpc(token, "mediatype.create", mt_params)
            n8n_mt_id = res["mediatypeids"][0]
            mt_action = "created"

        # 3. Attach n8n media to Admin while preserving all other media (including Discord)
        medias = []
        found_n8n_media = False
        for m in admin_user.get("medias", []):
            if str(m["mediatypeid"]) == str(n8n_mt_id):
                medias.append(
                    {
                        "mediatypeid": str(n8n_mt_id),
                        "sendto": N8N_WEBHOOK_URL,
                        "active": 0,
                        "severity": 60,  # Warning, Average, High, Disaster
                        "period": "1-7,00:00-24:00",
                    }
                )
                found_n8n_media = True
            else:
                medias.append(
                    {
                        "mediatypeid": str(m["mediatypeid"]),
                        "sendto": m["sendto"],
                        "active": int(m["active"]),
                        "severity": int(m["severity"]),
                        "period": m["period"],
                    }
                )
        if not found_n8n_media:
            medias.append(
                {
                    "mediatypeid": str(n8n_mt_id),
                    "sendto": N8N_WEBHOOK_URL,
                    "active": 0,
                    "severity": 60,
                    "period": "1-7,00:00-24:00",
                }
            )
        zabbix_rpc(token, "user.update", {"userid": admin_userid, "medias": medias})

        # 4. Pin legacy Discord action explicitly to Discord media type (no double-firing)
        actions = zabbix_rpc(
            token,
            "action.get",
            {
                "output": ["actionid", "name", "eventsource", "status", "esc_period"],
                "selectFilter": "extend",
                "selectOperations": "extend",
                "selectRecoveryOperations": "extend",
            },
        )
        actions_by_name = {a["name"]: a for a in actions}

        legacy_pinned = "not_found"
        if LEGACY_ACTION_NAME in actions_by_name:
            legacy = actions_by_name[LEGACY_ACTION_NAME]
            zabbix_rpc(
                token,
                "action.update",
                {
                    "actionid": legacy["actionid"],
                    "status": 0,
                    "operations": [
                        {
                            "operationtype": 0,
                            "esc_step_from": 1,
                            "esc_step_to": 1,
                            "esc_period": "0",
                            "opmessage_grp": [{"usrgrpid": str(admin_usrgrpid)}],
                            "opmessage": {
                                "default_msg": 1,
                                "mediatypeid": str(discord_mt_id),
                            },
                        }
                    ],
                    "recovery_operations": [
                        {
                            "operationtype": 11,
                            "opmessage": {"default_msg": 1},
                        }
                    ],
                },
            )
            legacy_pinned = f"pinned_to_discord(actionid={legacy['actionid']},mediatypeid={discord_mt_id})"

        # 5. Create or update dedicated n8n WF01 Trigger Action
        n8n_action_payload = {
            "name": N8N_ACTION_NAME,
            "eventsource": 0,  # Trigger events
            "status": 0,  # Enabled
            "esc_period": "1h",
            "filter": {
                "evaltype": 0,  # AND/OR -> AND across Host group and Trigger severity
                "conditions": [
                    {
                        "conditiontype": 0,  # Host group
                        "operator": 1,  # does not equal
                        "value": str(home_pc_groupid),
                    },
                    {
                        "conditiontype": 4,  # Trigger severity
                        "operator": 5,  # >=
                        "value": "2",  # Warning
                    },
                ],
            },
            "operations": [
                {
                    "operationtype": 0,
                    "esc_step_from": 1,
                    "esc_step_to": 1,
                    "esc_period": "0",
                    "opmessage_grp": [{"usrgrpid": str(admin_usrgrpid)}],
                    "opmessage": {
                        "default_msg": 1,
                        "mediatypeid": str(n8n_mt_id),
                    },
                }
            ],
            "recovery_operations": [
                {
                    "operationtype": 11,  # Notify all involved
                    "opmessage": {"default_msg": 1},
                }
            ],
        }

        if N8N_ACTION_NAME in actions_by_name:
            n8n_action_id = actions_by_name[N8N_ACTION_NAME]["actionid"]
            update_payload = {k: v for k, v in n8n_action_payload.items() if k != "eventsource"}
            zabbix_rpc(token, "action.update", {"actionid": n8n_action_id, **update_payload})
            n8n_action_state = "updated"
        else:
            res = zabbix_rpc(token, "action.create", n8n_action_payload)
            n8n_action_id = res["actionids"][0]
            n8n_action_state = "created"

        print(
            json.dumps(
                {
                    "ok": True,
                    "media_type": {"name": MEDIA_TYPE_NAME, "id": n8n_mt_id, "state": mt_action},
                    "admin_media_count": len(medias),
                    "legacy_discord_action": legacy_pinned,
                    "n8n_action": {"name": N8N_ACTION_NAME, "id": n8n_action_id, "state": n8n_action_state},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        delete_temp_token(tokenid)


if __name__ == "__main__":
    main()
