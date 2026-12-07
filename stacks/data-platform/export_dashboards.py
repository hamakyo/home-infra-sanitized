#!/usr/bin/env python3
"""Export Grafana UI-edited dashboards back into Git-tracked provisioning JSON files.

Usage:
  python3 stacks/data-platform/export_dashboards.py --dry-run
  python3 stacks/data-platform/export_dashboards.py
  python3 stacks/data-platform/export_dashboards.py --uid infra-governance-v1
  python3 stacks/data-platform/export_dashboards.py --include-new

Reads GF_SECURITY_ADMIN_USER / GF_SECURITY_ADMIN_PASSWORD from stacks/data-platform/.env
(or environment variables). Never prints secrets.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

STACK_DIR = Path(__file__).resolve().parent
ENV_FILE = STACK_DIR / ".env"
JSON_DIR = STACK_DIR / "grafana" / "provisioning" / "dashboards" / "json"
DEFAULT_URL = "https://bi.home.example.com"
DEFAULT_FOLDER = "Infra Governance"


def load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def make_auth_header(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def api_get(base_url: str, path: str, auth_header: str) -> Any:
    url = f"{base_url.rstrip('/')}{path}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": auth_header,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize_dashboard(dash: dict[str, Any], existing_version: int | None = None) -> dict[str, Any]:
    cleaned = json.loads(json.dumps(dash))
    cleaned.pop("id", None)
    cleaned.pop("iteration", None)
    cleaned["version"] = existing_version if existing_version is not None else 1
    return cleaned


def slugify_filename(uid: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", uid).strip("-").lower()
    if slug.endswith("-v1"):
        slug = slug[:-3]
    return f"{slug}.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export Grafana dashboards to provisioning JSON")
    parser.add_argument("--url", default=os.environ.get("GRAFANA_URL", DEFAULT_URL), help="Grafana base URL")
    parser.add_argument("--folder", default=DEFAULT_FOLDER, help="Grafana folder name for --include-new")
    parser.add_argument("--uid", action="append", default=[], help="Export only specific dashboard UID(s)")
    parser.add_argument("--include-new", action="store_true", help="Also export new UI-created dashboards in folder")
    parser.add_argument("--dry-run", action="store_true", help="Show changes without writing files")
    args = parser.parse_args()

    dotenv = load_dotenv(ENV_FILE)
    user = os.environ.get("GF_SECURITY_ADMIN_USER") or dotenv.get("GF_SECURITY_ADMIN_USER") or "breakglass-admin"
    password = os.environ.get("GF_SECURITY_ADMIN_PASSWORD") or dotenv.get("GF_SECURITY_ADMIN_PASSWORD")
    if not password:
        print("ERROR: GF_SECURITY_ADMIN_PASSWORD not found in environment or .env", file=sys.stderr)
        return 2

    auth_header = make_auth_header(user, password)

    uid_to_file: dict[str, Path] = {}
    for path in sorted(JSON_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        uid = data.get("uid")
        if uid:
            uid_to_file[uid] = path

    target_uids: list[str]
    if args.uid:
        target_uids = args.uid
    else:
        target_uids = list(uid_to_file.keys())
        if args.include_new:
            items = api_get(args.url, "/api/search?type=dash-db&limit=500", auth_header)
            for item in items:
                if item.get("folderTitle") == args.folder and item.get("uid") not in uid_to_file:
                    target_uids.append(item["uid"])

    updated = 0
    created = 0
    unchanged = 0

    for uid in target_uids:
        try:
            payload = api_get(args.url, f"/api/dashboards/uid/{urllib.parse.quote(uid, safe='')}", auth_header)
        except urllib.error.HTTPError as exc:
            print(f"ERROR: failed to fetch uid={uid}: HTTP {exc.code}", file=sys.stderr)
            return 1

        dash = payload.get("dashboard")
        if not isinstance(dash, dict):
            print(f"ERROR: unexpected response for uid={uid}", file=sys.stderr)
            return 1

        target_path = uid_to_file.get(uid) or (JSON_DIR / slugify_filename(uid))
        existing_data = json.loads(target_path.read_text(encoding="utf-8")) if target_path.exists() else None
        existing_version = existing_data.get("version") if isinstance(existing_data, dict) else None

        normalized = normalize_dashboard(dash, existing_version=existing_version)
        rendered = json.dumps(normalized, indent=2, ensure_ascii=False) + "\n"

        if existing_data is not None:
            existing_normalized = normalize_dashboard(existing_data, existing_version=existing_version)
            if existing_normalized == normalized:
                unchanged += 1
                print(f"UNCHANGED {target_path.name} ({uid})")
                continue
            updated += 1
            action = "WOULD_UPDATE" if args.dry_run else "UPDATED"
        else:
            created += 1
            action = "WOULD_CREATE" if args.dry_run else "CREATED"

        if not args.dry_run:
            target_path.write_text(rendered, encoding="utf-8")
        print(f"{action} {target_path.name} ({uid})")

    print(f"SUMMARY: updated={updated} created={created} unchanged={unchanged} dry_run={args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
