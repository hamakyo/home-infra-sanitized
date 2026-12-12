#!/usr/bin/env python3
"""Read Linux auditd events incrementally and push sanitized counters to Zabbix Trapper.

Designed to run every 5 minutes via `home-infra-audit-monitor.timer`.
- Tracks /var/log/audit/audit.log by (inode, byte offset) so each event is counted once.
- Classifies high-risk audit keys (`home_infra_env`, `gh_auth_write`, `ssh_auth_keys`,
  `ssh_config`, `sudoers_change`, `identity_files`, `priv_esc`) separately from `sudo_exec`.
- Never emits file contents or command arguments to Zabbix / Discord.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

AUDIT_LOG = Path("/var/log/audit/audit.log")
STATE_FILE = Path("/var/lib/home-infra-audit/state.json")
ZABBIX_CONTAINER = os.environ.get("ZABBIX_SERVER_CONTAINER", "zabbix-server")
ZABBIX_HOST = os.environ.get("ZABBIX_HOST", "ubuntu-desktop")

CRITICAL_KEYS = frozenset(
    {
        "home_infra_env",
        "gh_auth_write",
        "ssh_auth_keys",
        "ssh_config",
        "sudoers_change",
        "identity_files",
        "priv_esc",
    }
)
SUDO_KEYS = frozenset({"sudo_exec"})
ALL_TRACKED_KEYS = CRITICAL_KEYS | SUDO_KEYS

KEY_RE = re.compile(r'\bkey="([A-Za-z0-9_-]+)"')
MSG_ID_RE = re.compile(r"msg=audit\(([^)]+)\):")


def parse_audit_lines(lines: list[str]) -> dict[str, object]:
    """Deduplicate multi-line audit records by audit message ID and classify tracked keys."""
    seen_event_keys: set[tuple[str, str]] = set()
    key_counts: Counter[str] = Counter()

    for line in lines:
        km = KEY_RE.search(line)
        if not km:
            continue
        key = km.group(1)
        if key not in ALL_TRACKED_KEYS:
            continue
        mm = MSG_ID_RE.search(line)
        event_id = mm.group(1) if mm else line[:64]
        pair = (event_id, key)
        if pair in seen_event_keys:
            continue
        seen_event_keys.add(pair)
        key_counts[key] += 1

    critical_count = sum(v for k, v in key_counts.items() if k in CRITICAL_KEYS)
    sudo_count = sum(v for k, v in key_counts.items() if k in SUDO_KEYS)
    total_count = critical_count + sudo_count

    if key_counts:
        summary = ", ".join(f"{k}={v}" for k, v in sorted(key_counts.items()))
    else:
        summary = "ok (0 tracked events)"

    return {
        "critical": critical_count,
        "sudo": sudo_count,
        "total": total_count,
        "by_key": dict(key_counts),
        "summary": summary[:240],
    }


def read_incremental(log_path: Path, state_path: Path, dry_run: bool = False) -> list[str]:
    if not log_path.exists():
        return []
    st = log_path.stat()
    inode = st.st_ino
    size = st.st_size

    prev_inode = None
    prev_offset = 0
    if state_path.exists():
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            prev_inode = saved.get("inode")
            prev_offset = int(saved.get("offset", 0))
        except Exception:
            prev_inode = None
            prev_offset = 0

    if prev_inode != inode or prev_offset > size:
        # First run or log rotated: on very first run (no state file), seek to EOF so historical noise is not replayed
        start_offset = size if prev_inode is None else 0
    else:
        start_offset = prev_offset

    with log_path.open("r", encoding="utf-8", errors="ignore") as f:
        f.seek(start_offset)
        content = f.read()
        end_offset = f.tell()

    if not dry_run:
        state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        state_path.write_text(
            json.dumps({"inode": inode, "offset": end_offset}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.chmod(state_path, 0o600)

    return content.splitlines()


def check_auditd_active() -> int:
    proc = subprocess.run(
        ["systemctl", "is-active", "auditd"],
        capture_output=True,
        text=True,
        check=False,
    )
    return 1 if proc.stdout.strip() == "active" else 0


def send_to_zabbix(items: dict[str, object]) -> None:
    lines = []
    for key, val in items.items():
        if isinstance(val, str):
            safe_val = val.replace("\n", " ").replace('"', "'")
            lines.append(f'{ZABBIX_HOST} {key} "{safe_val}"')
        else:
            lines.append(f"{ZABBIX_HOST} {key} {val}")
    payload = "\n".join(lines) + "\n"
    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            ZABBIX_CONTAINER,
            "zabbix_sender",
            "-z",
            "127.0.0.1",
            "-p",
            "10051",
            "-i",
            "-",
        ],
        input=payload,
        text=True,
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Push minimal auditd counters to Zabbix Trapper.")
    parser.add_argument("--dry-run", action="store_true", help="Do not save cursor or send to Zabbix")
    parser.add_argument("--log-file", type=Path, default=AUDIT_LOG)
    parser.add_argument("--state-file", type=Path, default=STATE_FILE)
    args = parser.parse_args()

    active = check_auditd_active()
    lines = read_incremental(args.log_file, args.state_file, dry_run=args.dry_run)
    parsed = parse_audit_lines(lines)

    metrics = {
        "audit.service.active": active,
        "audit.events.critical": parsed["critical"],
        "audit.events.sudo": parsed["sudo"],
        "audit.events.total": parsed["total"],
        "audit.events.summary": parsed["summary"],
    }
    if args.dry_run:
        print(json.dumps(metrics, ensure_ascii=False))
        return 0

    send_to_zabbix(metrics)
    print(json.dumps({"ok": True, **metrics}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
