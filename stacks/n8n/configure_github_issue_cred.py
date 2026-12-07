#!/usr/bin/env python3
"""Idempotently import/update n8n encrypted credential `cred-github-issues` and WF01.

Reads `GITHUB_ISSUES_TOKEN` from `stacks/n8n/.env` (a least-privilege GitHub
Fine-grained PAT scoped only to `example-user/home-infra-sanitized` with `Issues: Read and write`).
When `--allow-placeholder` is passed and `GITHUB_ISSUES_TOKEN` is absent, registers
a safe non-functional placeholder so WF01 can still run fail-safe (Discord triage
succeeds while GitHub Issue creation reports `unconfigured_or_forbidden`).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

STACK_DIR = Path(__file__).resolve().parent
ENV_FILE = STACK_DIR / ".env"
WF01_FILE = STACK_DIR / "workflows" / "wf01-zabbix-alert-rag-triage.json"
N8N_CONTAINER = "n8n"
CRED_ID = "cred-github-issues"
CRED_NAME = "GitHub Home-Infra Issues Bearer"
WF01_ID = "wf01ZabbixRagTriage"


def read_env_value(env_path: Path, key: str) -> str:
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        if k.strip() == key:
            return v.strip().strip("'\"")
    return ""


def import_credential(token: str) -> None:
    payload = [
        {
            "id": CRED_ID,
            "name": CRED_NAME,
            "type": "httpHeaderAuth",
            "data": {
                "name": "Authorization",
                "value": f"Bearer {token}",
            },
        }
    ]
    tmp_path = "/tmp/import-cred-github-issues.json"
    raw = json.dumps(payload, ensure_ascii=False)
    try:
        subprocess.run(
            ["docker", "exec", "-i", N8N_CONTAINER, "sh", "-c", f"umask 077 && cat > {tmp_path}"],
            input=raw,
            text=True,
            check=True,
        )
        subprocess.run(
            ["docker", "exec", N8N_CONTAINER, "n8n", "import:credentials", f"--input={tmp_path}"],
            check=True,
        )
    finally:
        subprocess.run(
            ["docker", "exec", N8N_CONTAINER, "rm", "-f", tmp_path],
            check=False,
        )


def import_and_publish_wf01() -> None:
    if not WF01_FILE.exists():
        raise FileNotFoundError(f"Workflow file not found: {WF01_FILE}")
    tmp_path = "/tmp/import-wf01.json"
    raw = WF01_FILE.read_text(encoding="utf-8")
    try:
        subprocess.run(
            ["docker", "exec", "-i", N8N_CONTAINER, "sh", "-c", f"umask 077 && cat > {tmp_path}"],
            input=raw,
            text=True,
            check=True,
        )
        subprocess.run(
            ["docker", "exec", N8N_CONTAINER, "n8n", "import:workflow", f"--input={tmp_path}"],
            check=True,
        )
        subprocess.run(
            ["docker", "exec", N8N_CONTAINER, "n8n", "publish:workflow", f"--id={WF01_ID}"],
            check=True,
        )
    finally:
        subprocess.run(
            ["docker", "exec", N8N_CONTAINER, "rm", "-f", tmp_path],
            check=False,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure GitHub Issue credential and WF01 in n8n.")
    parser.add_argument(
        "--allow-placeholder",
        action="store_true",
        help="Allow placeholder credential when GITHUB_ISSUES_TOKEN is not yet set in stacks/n8n/.env",
    )
    parser.add_argument(
        "--skip-workflow",
        action="store_true",
        help="Update only cred-github-issues without re-importing WF01",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="Restart n8n container after updating workflow so webhook routes reload cleanly",
    )
    args = parser.parse_args()

    token = read_env_value(ENV_FILE, "GITHUB_ISSUES_TOKEN")
    placeholder_used = False
    if not token:
        if not args.allow_placeholder:
            print(
                "ERROR: GITHUB_ISSUES_TOKEN is not set in stacks/n8n/.env. "
                "Add a Fine-grained PAT (example-user/home-infra-sanitized, Issues: Read and write) "
                "or pass --allow-placeholder for fail-safe staging.",
                file=sys.stderr,
            )
            return 1
        token = "UNCONFIGURED_PLACEHOLDER"
        placeholder_used = True

    import_credential(token)
    if placeholder_used:
        print(f"Imported placeholder credential {CRED_ID} (GitHub Issue sync stays fail-safe skipped until real PAT is set).")
    else:
        print(f"Imported encrypted credential {CRED_ID} from stacks/n8n/.env (value omitted).")

    if not args.skip_workflow:
        import_and_publish_wf01()
        print(f"Imported and published workflow {WF01_ID}.")

    if args.restart:
        subprocess.run(["docker", "restart", N8N_CONTAINER], check=True)
        print(f"Restarted container {N8N_CONTAINER}.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
