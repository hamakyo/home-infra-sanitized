#!/usr/bin/env python3
"""Validate data/external-services.yaml and optionally check .env key drift.

Never reads or logs secret values from .env files: only key names and file modes.

Usage:
  python3 scripts/validate_external_services.py
  python3 scripts/validate_external_services.py --check-env-root /home/infra-admin/dev/home-infra/stacks --host ubuntu-desktop
"""

from __future__ import annotations

import argparse
import datetime
import re
import sys
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError as exc:
    raise SystemExit(
        "PyYAML is required (on macOS try /usr/bin/python3 or `uv run --with pyyaml`)."
    ) from exc


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_YAML = REPO_ROOT / "data" / "external-services.yaml"

TOP_KEYS = {"schema_version", "updated_at", "services", "nhis", "env_files"}

SERVICE_KEYS = {
    "id",
    "name",
    "category",
    "criticality",
    "status",
    "billing_model",
    "subscription_id",
    "account_scope",
    "auth_posture",
    "dependencies",
    "manage_url",
    "docs_refs",
    "note",
}
SERVICE_CATEGORIES = {
    "dns_tls",
    "network",
    "backup_storage",
    "vcs",
    "mdm",
    "ai_llm",
    "notification",
    "threat_intel",
    "identity_vault",
    "other",
}
CRITICALITIES = {"tier1", "tier2", "tier3"}
SERVICE_STATUSES = {"active", "planned", "paused", "decommissioned"}
BILLING_MODELS = {"free", "freemium", "usage_based", "paid"}
ACCOUNT_SCOPES = {"personal", "infra_dedicated", "anonymous_feed"}
AUTH_POSTURE_KEYS = {"login_method", "mfa_enabled", "vault_ref", "verified_at"}
LOGIN_METHODS = {"passkey", "sso", "password_mfa", "password_only", "none", "unverified"}

NHI_KEYS = {
    "id",
    "service_id",
    "kind",
    "status",
    "owner_stack",
    "scope_summary",
    "storage",
    "issued_at",
    "expires_at",
    "rotation_policy",
    "rotation_doc",
    "note",
}
NHI_KINDS = {
    "api_token",
    "api_key",
    "fine_grained_pat",
    "pat",
    "s3_key_pair",
    "webhook",
    "apns_certificate",
    "node_key",
    "cli_token",
    "oauth_app",
    "ssh_key",
}
NHI_STATUSES = {"active", "rotating", "revoked"}
NHI_STORAGE_KEYS = {"host", "path", "env_keys", "vault_ref"}
ROTATION_POLICIES = {
    "expiry_tracked",
    "annual_required",
    "periodic_review",
    "on_compromise",
    "none_key_expiry_disabled",
}

ENV_FILE_KEYS = {"host", "path", "expected_mode", "backed_up_to_b2", "keys"}
ENV_KEY_ITEM_KEYS = {"name", "classification", "nhi_id"}
ENV_KEY_CLASSIFICATIONS = {"external_nhi", "internal_secret", "config"}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SVC_ID_RE = re.compile(r"^svc-[a-z0-9][a-z0-9-]*$")
NHI_ID_RE = re.compile(r"^nhi-[a-z0-9][a-z0-9-]*$")
SUB_ID_RE = re.compile(r"^sub-\d{3}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MODE_RE = re.compile(r"^0[0-7]{3}$")

# Patterns that strongly indicate a real secret value was accidentally committed.
SECRET_PATTERNS = [
    ("GitHub classic PAT", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("GitLab PAT", re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b")),
    ("Discord Webhook URL", re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]+")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private Key PEM", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
]


def _check_date(value: object, ctx: str, errors: list[str], *, allow_none: bool = True) -> None:
    if value is None:
        if not allow_none:
            errors.append(f"{ctx}: date is required")
        return
    if not isinstance(value, str) or not DATE_RE.match(value):
        errors.append(f"{ctx}: expected YYYY-MM-DD string, got {value!r}")
        return
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        errors.append(f"{ctx}: invalid calendar date {value!r}")


def _check_keys(obj: dict, allowed: set[str], required: set[str], ctx: str, errors: list[str]) -> None:
    actual = set(obj.keys())
    unknown = sorted(actual - allowed)
    missing = sorted(required - actual)
    if unknown:
        errors.append(f"{ctx}: unknown keys {unknown}")
    if missing:
        errors.append(f"{ctx}: missing required keys {missing}")


def scan_for_secrets(raw_text: str) -> list[str]:
    findings: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(raw_text):
            findings.append(f"potential secret detected ({label})")
    return findings


def validate_data(data: object, *, repo_root: Path | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["top-level document must be a mapping"]

    _check_keys(data, TOP_KEYS, TOP_KEYS, "root", errors)
    if data.get("schema_version") != 1:
        errors.append(f"root.schema_version: expected 1, got {data.get('schema_version')!r}")
    _check_date(data.get("updated_at"), "root.updated_at", errors, allow_none=False)

    services = data.get("services")
    nhis = data.get("nhis")
    env_files = data.get("env_files")

    if not isinstance(services, list) or not services:
        errors.append("root.services: must be a non-empty list")
        services = []
    if not isinstance(nhis, list):
        errors.append("root.nhis: must be a list")
        nhis = []
    if not isinstance(env_files, list):
        errors.append("root.env_files: must be a list")
        env_files = []

    service_ids: set[str] = set()
    for idx, svc in enumerate(services):
        ctx = f"services[{idx}]"
        if not isinstance(svc, dict):
            errors.append(f"{ctx}: must be a mapping")
            continue
        _check_keys(svc, SERVICE_KEYS, SERVICE_KEYS, ctx, errors)
        sid = svc.get("id")
        if not isinstance(sid, str) or not SVC_ID_RE.match(sid):
            errors.append(f"{ctx}.id: invalid service id {sid!r}")
        elif sid in service_ids:
            errors.append(f"{ctx}.id: duplicate service id {sid!r}")
        else:
            service_ids.add(sid)

        if not isinstance(svc.get("name"), str) or not svc["name"].strip():
            errors.append(f"{ctx}.name: must be non-empty string")
        if svc.get("category") not in SERVICE_CATEGORIES:
            errors.append(f"{ctx}.category: invalid {svc.get('category')!r}")
        if svc.get("criticality") not in CRITICALITIES:
            errors.append(f"{ctx}.criticality: invalid {svc.get('criticality')!r}")
        if svc.get("status") not in SERVICE_STATUSES:
            errors.append(f"{ctx}.status: invalid {svc.get('status')!r}")
        if svc.get("billing_model") not in BILLING_MODELS:
            errors.append(f"{ctx}.billing_model: invalid {svc.get('billing_model')!r}")
        sub_id = svc.get("subscription_id")
        if sub_id is not None and (not isinstance(sub_id, str) or not SUB_ID_RE.match(sub_id)):
            errors.append(f"{ctx}.subscription_id: expected sub-XXX or null, got {sub_id!r}")
        if svc.get("account_scope") not in ACCOUNT_SCOPES:
            errors.append(f"{ctx}.account_scope: invalid {svc.get('account_scope')!r}")

        ap = svc.get("auth_posture")
        if not isinstance(ap, dict):
            errors.append(f"{ctx}.auth_posture: must be a mapping")
        else:
            _check_keys(ap, AUTH_POSTURE_KEYS, AUTH_POSTURE_KEYS, f"{ctx}.auth_posture", errors)
            if ap.get("login_method") not in LOGIN_METHODS:
                errors.append(f"{ctx}.auth_posture.login_method: invalid {ap.get('login_method')!r}")
            mfa = ap.get("mfa_enabled")
            if mfa is not None and not isinstance(mfa, bool):
                errors.append(f"{ctx}.auth_posture.mfa_enabled: expected bool or null")
            vr = ap.get("vault_ref")
            if vr is not None and not isinstance(vr, str):
                errors.append(f"{ctx}.auth_posture.vault_ref: expected str or null")
            _check_date(ap.get("verified_at"), f"{ctx}.auth_posture.verified_at", errors)

        deps = svc.get("dependencies")
        if not isinstance(deps, list) or not all(isinstance(d, str) and d.strip() for d in deps):
            errors.append(f"{ctx}.dependencies: must be a list of non-empty strings")

        url = svc.get("manage_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            errors.append(f"{ctx}.manage_url: must start with https://, got {url!r}")

        docs_refs = svc.get("docs_refs")
        if not isinstance(docs_refs, list) or not all(isinstance(d, str) and d.strip() for d in docs_refs):
            errors.append(f"{ctx}.docs_refs: must be a list of non-empty strings")
        elif repo_root is not None:
            for dref in docs_refs:
                if not (repo_root / dref).exists():
                    errors.append(f"{ctx}.docs_refs: file not found {dref!r}")

        if not isinstance(svc.get("note"), str):
            errors.append(f"{ctx}.note: must be string")

    nhi_ids: set[str] = set()
    nhi_env_pairs: dict[tuple[str, str, str], str] = {}
    for idx, nhi in enumerate(nhis):
        ctx = f"nhis[{idx}]"
        if not isinstance(nhi, dict):
            errors.append(f"{ctx}: must be a mapping")
            continue
        _check_keys(nhi, NHI_KEYS, NHI_KEYS, ctx, errors)
        nid = nhi.get("id")
        if not isinstance(nid, str) or not NHI_ID_RE.match(nid):
            errors.append(f"{ctx}.id: invalid nhi id {nid!r}")
        elif nid in nhi_ids:
            errors.append(f"{ctx}.id: duplicate nhi id {nid!r}")
        else:
            nhi_ids.add(nid)

        if nhi.get("service_id") not in service_ids:
            errors.append(f"{ctx}.service_id: unknown service_id {nhi.get('service_id')!r}")
        if nhi.get("kind") not in NHI_KINDS:
            errors.append(f"{ctx}.kind: invalid {nhi.get('kind')!r}")
        if nhi.get("status") not in NHI_STATUSES:
            errors.append(f"{ctx}.status: invalid {nhi.get('status')!r}")
        if not isinstance(nhi.get("owner_stack"), str) or not nhi["owner_stack"].strip():
            errors.append(f"{ctx}.owner_stack: must be non-empty string")
        if not isinstance(nhi.get("scope_summary"), str) or not nhi["scope_summary"].strip():
            errors.append(f"{ctx}.scope_summary: must be non-empty string")

        st = nhi.get("storage")
        if not isinstance(st, dict):
            errors.append(f"{ctx}.storage: must be a mapping")
        else:
            _check_keys(st, NHI_STORAGE_KEYS, NHI_STORAGE_KEYS, f"{ctx}.storage", errors)
            host = st.get("host")
            path = st.get("path")
            env_keys = st.get("env_keys")
            if not isinstance(host, str) or not host.strip():
                errors.append(f"{ctx}.storage.host: must be non-empty string")
            if not isinstance(path, str) or not path.strip():
                errors.append(f"{ctx}.storage.path: must be non-empty string")
            if not isinstance(env_keys, list) or not all(
                isinstance(k, str) and ENV_KEY_RE.match(k) for k in env_keys
            ):
                errors.append(f"{ctx}.storage.env_keys: must be list of valid env var names")
            elif isinstance(host, str) and isinstance(path, str) and isinstance(nid, str):
                for ek in env_keys:
                    pair = (host, path, ek)
                    if pair in nhi_env_pairs:
                        errors.append(
                            f"{ctx}.storage.env_keys: duplicate mapping for {pair} "
                            f"(already mapped to {nhi_env_pairs[pair]})"
                        )
                    else:
                        nhi_env_pairs[pair] = nid
            vr = st.get("vault_ref")
            if vr is not None and not isinstance(vr, str):
                errors.append(f"{ctx}.storage.vault_ref: expected str or null")

        _check_date(nhi.get("issued_at"), f"{ctx}.issued_at", errors)
        _check_date(nhi.get("expires_at"), f"{ctx}.expires_at", errors)
        if (
            isinstance(nhi.get("issued_at"), str)
            and isinstance(nhi.get("expires_at"), str)
            and DATE_RE.match(nhi["issued_at"])
            and DATE_RE.match(nhi["expires_at"])
            and nhi["expires_at"] < nhi["issued_at"]
        ):
            errors.append(f"{ctx}: expires_at ({nhi['expires_at']}) precedes issued_at ({nhi['issued_at']})")

        if nhi.get("rotation_policy") not in ROTATION_POLICIES:
            errors.append(f"{ctx}.rotation_policy: invalid {nhi.get('rotation_policy')!r}")
        rdoc = nhi.get("rotation_doc")
        if not isinstance(rdoc, str) or not rdoc.strip():
            errors.append(f"{ctx}.rotation_doc: must be non-empty string")
        elif repo_root is not None and not (repo_root / rdoc).exists():
            errors.append(f"{ctx}.rotation_doc: file not found {rdoc!r}")
        if not isinstance(nhi.get("note"), str):
            errors.append(f"{ctx}.note: must be string")

    seen_env_files: set[tuple[str, str]] = set()
    env_file_nhi_pairs: dict[tuple[str, str, str], str] = {}
    for idx, ef in enumerate(env_files):
        ctx = f"env_files[{idx}]"
        if not isinstance(ef, dict):
            errors.append(f"{ctx}: must be a mapping")
            continue
        _check_keys(ef, ENV_FILE_KEYS, ENV_FILE_KEYS, ctx, errors)
        host = ef.get("host")
        path = ef.get("path")
        if not isinstance(host, str) or not host.strip():
            errors.append(f"{ctx}.host: must be non-empty string")
        if not isinstance(path, str) or not path.strip():
            errors.append(f"{ctx}.path: must be non-empty string")
        if isinstance(host, str) and isinstance(path, str):
            fp = (host, path)
            if fp in seen_env_files:
                errors.append(f"{ctx}: duplicate env file {fp}")
            seen_env_files.add(fp)
        mode = ef.get("expected_mode")
        if not isinstance(mode, str) or not MODE_RE.match(mode):
            errors.append(f"{ctx}.expected_mode: expected 4-digit octal like '0600', got {mode!r}")
        if not isinstance(ef.get("backed_up_to_b2"), bool):
            errors.append(f"{ctx}.backed_up_to_b2: must be bool")

        keys = ef.get("keys")
        if not isinstance(keys, list) or not keys:
            errors.append(f"{ctx}.keys: must be a non-empty list")
            continue
        seen_key_names: set[str] = set()
        for kidx, kitem in enumerate(keys):
            kctx = f"{ctx}.keys[{kidx}]"
            if not isinstance(kitem, dict):
                errors.append(f"{kctx}: must be a mapping")
                continue
            _check_keys(kitem, ENV_KEY_ITEM_KEYS, {"name", "classification"}, kctx, errors)
            kname = kitem.get("name")
            if not isinstance(kname, str) or not ENV_KEY_RE.match(kname):
                errors.append(f"{kctx}.name: invalid env key name {kname!r}")
            elif kname in seen_key_names:
                errors.append(f"{kctx}.name: duplicate env key {kname!r}")
            else:
                seen_key_names.add(kname)

            cls = kitem.get("classification")
            if cls not in ENV_KEY_CLASSIFICATIONS:
                errors.append(f"{kctx}.classification: invalid {cls!r}")
            elif cls == "external_nhi":
                ref = kitem.get("nhi_id")
                if not isinstance(ref, str) or ref not in nhi_ids:
                    errors.append(f"{kctx}.nhi_id: external_nhi requires valid nhi_id, got {ref!r}")
                elif isinstance(host, str) and isinstance(path, str) and isinstance(kname, str):
                    env_file_nhi_pairs[(host, path, kname)] = ref
            else:
                if "nhi_id" in kitem and kitem["nhi_id"] is not None:
                    errors.append(f"{kctx}.nhi_id: only allowed when classification is external_nhi")

    # Cross-check bidirectional consistency between nhis[].storage.env_keys and env_files[].keys
    for pair, nid in sorted(nhi_env_pairs.items()):
        if env_file_nhi_pairs.get(pair) != nid:
            errors.append(
                f"cross-check: nhi {nid} references {pair} but env_files maps it to "
                f"{env_file_nhi_pairs.get(pair)!r}"
            )
    for pair, nid in sorted(env_file_nhi_pairs.items()):
        if nhi_env_pairs.get(pair) != nid:
            errors.append(
                f"cross-check: env_files maps {pair} to {nid} but nhi storage.env_keys does not list it"
            )

    return errors


def extract_env_key_names(path: Path) -> set[str]:
    """Extract only variable names from an .env file; never return values."""
    keys: set[str] = set()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if ENV_KEY_RE.match(key):
            keys.add(key)
    return keys


def check_env_root_drift(data: dict, stacks_root: Path, *, host: str = "ubuntu-desktop") -> list[str]:
    """Compare live stacks/**/.env key names and permissions against data/external-services.yaml."""
    errors: list[str] = []
    if not stacks_root.is_dir():
        return [f"stacks root not found: {stacks_root}"]

    expected: dict[str, tuple[str, set[str]]] = {}
    for ef in data.get("env_files", []):
        if ef.get("host") != host:
            continue
        rel = str(ef["path"])
        if rel.startswith("stacks/"):
            expected[rel] = (str(ef["expected_mode"]), {k["name"] for k in ef["keys"]})

    actual_paths: dict[str, Path] = {}
    for p in sorted(stacks_root.rglob(".env")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = f"stacks/{p.relative_to(stacks_root).as_posix()}"
        actual_paths[rel] = p

    for rel in sorted(set(actual_paths) - set(expected)):
        errors.append(f"drift: unregistered .env file on {host}: {rel}")
    for rel in sorted(set(expected) - set(actual_paths)):
        errors.append(f"drift: registered .env file missing on {host}: {rel}")

    for rel in sorted(set(actual_paths) & set(expected)):
        p = actual_paths[rel]
        exp_mode, exp_keys = expected[rel]
        actual_mode = f"0{p.stat().st_mode & 0o777:03o}"
        if actual_mode != exp_mode:
            errors.append(f"drift: {rel} mode={actual_mode} expected={exp_mode}")
        actual_keys = extract_env_key_names(p)
        shadow = sorted(actual_keys - exp_keys)
        missing = sorted(exp_keys - actual_keys)
        if shadow:
            errors.append(f"drift: {rel} unregistered keys (Shadow NHI candidate): {shadow}")
        if missing:
            errors.append(f"drift: {rel} registered keys absent on host: {missing}")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate external-services.yaml inventory")
    parser.add_argument("--file", type=Path, default=DEFAULT_YAML, help="Path to external-services.yaml")
    parser.add_argument(
        "--check-env-root",
        type=Path,
        default=None,
        help="Optional path to stacks/ directory to check live .env key-name drift (values are never read)",
    )
    parser.add_argument("--host", default="ubuntu-desktop", help="Host filter for --check-env-root")
    parser.add_argument(
        "--skip-doc-check",
        action="store_true",
        help="Skip verifying docs_refs/rotation_doc paths exist on disk",
    )
    args = parser.parse_args(argv)

    raw = args.file.read_text(encoding="utf-8")
    errors = scan_for_secrets(raw)
    data = yaml.safe_load(raw)
    repo_root = None if args.skip_doc_check else args.file.resolve().parent.parent
    errors.extend(validate_data(data, repo_root=repo_root))

    if args.check_env_root is not None and isinstance(data, dict):
        errors.extend(check_env_root_drift(data, args.check_env_root, host=args.host))

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    svc_count = len(data["services"])
    nhi_count = len(data["nhis"])
    env_count = len(data["env_files"])
    key_count = sum(len(ef["keys"]) for ef in data["env_files"])
    print(
        f"OK: {args.file} valid "
        f"(services={svc_count}, nhis={nhi_count}, env_files={env_count}, env_keys={key_count})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
