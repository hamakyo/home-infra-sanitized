#!/usr/bin/env python3
"""Idempotently configure Authentik real-time security audit notifications to n8n WF03.

Creates/updates:
1. NotificationWebhookMapping `n8n-wf03-security-headers` (X-Webhook-Token from stacks/n8n/.env)
2. NotificationWebhookMapping `n8n-wf03-security-body` (sanitized event JSON without raw secret context)
3. NotificationTransport `n8n-wf03-security-webhook` (mode=webhook, send_once=True)
4. ExpressionPolicy `policy-n8n-wf03-security-audit` (high-signal security events only)
5. NotificationRule `notify-n8n-wf03-security-audit` bound to `authentik Admins` + policy + transport
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

STACK_DIR = Path(__file__).resolve().parent
N8N_ENV_FILE = STACK_DIR / ".env"
WEBHOOK_URL = "https://n8n.home.example.com/webhook/authentik-security"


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


def main() -> None:
    webhook_token = read_env_value(N8N_ENV_FILE, "N8N_WEBHOOK_TOKEN")
    token_repr = json.dumps(webhook_token)

    header_expr = f"return {{'X-Webhook-Token': {token_repr}, 'Content-Type': 'application/json'}}"
    body_expr = """ev = notification.event
ev_user = (ev.user if isinstance(ev.user, dict) else {}) if ev else {}
ev_ctx = (ev.context if isinstance(ev.context, dict) else {}) if ev else {}
model = ev_ctx.get('model') if isinstance(ev_ctx.get('model'), dict) else {}
return {
    'event_id': str(ev.event_uuid) if ev else '',
    'action': str(ev.action) if ev else '',
    'severity': str(notification.severity or 'warning'),
    'username': str(ev_user.get('username') or notification.user.username or ''),
    'user_email': str(ev_user.get('email') or ''),
    'client_ip': str(ev.client_ip or '') if ev else '',
    'app': str(ev.app or '') if ev else '',
    'model_app': str(model.get('app') or ''),
    'model_name': str(model.get('model_name') or ''),
    'model_label': str(model.get('name') or ''),
    'created': ev.created.isoformat() if ev and ev.created else '',
    'body': str(notification.body or '')[:500],
}"""

    policy_expr = """ev = request.context.get('event')
if not ev:
    return False
action = str(ev.action or '')
high_signal = {
    'login_failed',
    'suspicious_request',
    'impersonation_started',
    'password_set',
    'secret_view',
    'secret_rotate',
    'user_write',
}
if action in high_signal:
    return True
ev_user = ev.user if isinstance(ev.user, dict) else {}
if action == 'login' and str(ev_user.get('username') or '') == 'akadmin':
    return True
if action == 'model_deleted':
    ctx = ev.context if isinstance(ev.context, dict) else {}
    model = ctx.get('model') if isinstance(ctx.get('model'), dict) else {}
    app = str(model.get('app') or '')
    model_name = str(model.get('model_name') or '')
    if 'authenticator' in app or model_name in {'group', 'token', 'user'}:
        return True
return False"""

    ak_script = f"""
import json
from authentik.core.models import Group
from authentik.events.models import (
    NotificationRule,
    NotificationSeverity,
    NotificationTransport,
    NotificationWebhookMapping,
    TransportMode,
)
from authentik.policies.expression.models import ExpressionPolicy
from authentik.policies.models import PolicyBinding, PolicyEngineMode

hdr_map, hdr_created = NotificationWebhookMapping.objects.update_or_create(
    name="n8n-wf03-security-headers",
    defaults={{"expression": {json.dumps(header_expr)}}},
)
body_map, body_created = NotificationWebhookMapping.objects.update_or_create(
    name="n8n-wf03-security-body",
    defaults={{"expression": {json.dumps(body_expr)}}},
)
transport, tr_created = NotificationTransport.objects.update_or_create(
    name="n8n-wf03-security-webhook",
    defaults={{
        "mode": TransportMode.WEBHOOK,
        "send_once": True,
        "webhook_url": {json.dumps(WEBHOOK_URL)},
        "webhook_mapping_headers": hdr_map,
        "webhook_mapping_body": body_map,
    }},
)
policy, pol_created = ExpressionPolicy.objects.update_or_create(
    name="policy-n8n-wf03-security-audit",
    defaults={{"expression": {json.dumps(policy_expr)}}},
)
admins_group = Group.objects.get(name="authentik Admins")
rule, rule_created = NotificationRule.objects.update_or_create(
    name="notify-n8n-wf03-security-audit",
    defaults={{
        "destination_group": admins_group,
        "severity": NotificationSeverity.ALERT,
        "policy_engine_mode": PolicyEngineMode.MODE_ANY,
    }},
)
rule.transports.set([transport])
PolicyBinding.objects.update_or_create(
    target=rule,
    policy=policy,
    defaults={{"order": 0, "enabled": True, "negate": False, "timeout": 30}},
)

print("RESULT_JSON:" + json.dumps({{
    "ok": True,
    "headers_mapping": "created" if hdr_created else "updated",
    "body_mapping": "created" if body_created else "updated",
    "transport": {{"name": transport.name, "state": "created" if tr_created else "updated", "send_once": transport.send_once}},
    "policy": {{"name": policy.name, "state": "created" if pol_created else "updated"}},
    "rule": {{"name": rule.name, "state": "created" if rule_created else "updated", "group": admins_group.name}},
}}, ensure_ascii=False))
"""

    proc = subprocess.run(
        ["docker", "exec", "-i", "authentik-server", "ak", "shell"],
        input=ak_script,
        text=True,
        capture_output=True,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("RESULT_JSON:"):
            print(line.removeprefix("RESULT_JSON:"))
            return
    raise RuntimeError(f"Unexpected ak shell output:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    main()
