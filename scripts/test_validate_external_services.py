#!/usr/bin/env python3
"""Unit tests for scripts/validate_external_services.py."""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path

import yaml

from validate_external_services import (
    DEFAULT_YAML,
    check_env_root_drift,
    scan_for_secrets,
    validate_data,
)


class ValidateExternalServicesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = DEFAULT_YAML.read_text(encoding="utf-8")
        self.data = yaml.safe_load(self.raw)

    def test_repo_inventory_is_valid_and_has_no_secrets(self) -> None:
        self.assertEqual(scan_for_secrets(self.raw), [])
        self.assertEqual(validate_data(self.data, repo_root=DEFAULT_YAML.parent.parent), [])

    def test_rejects_unknown_key(self) -> None:
        broken = copy.deepcopy(self.data)
        broken["services"][0]["typo_field"] = "x"
        errs = validate_data(broken)
        self.assertTrue(any("unknown keys" in e for e in errs))

    def test_rejects_duplicate_service_id(self) -> None:
        broken = copy.deepcopy(self.data)
        broken["services"].append(copy.deepcopy(broken["services"][0]))
        errs = validate_data(broken)
        self.assertTrue(any("duplicate service id" in e for e in errs))

    def test_rejects_broken_service_foreign_key(self) -> None:
        broken = copy.deepcopy(self.data)
        broken["nhis"][0]["service_id"] = "svc-nonexistent"
        errs = validate_data(broken)
        self.assertTrue(any("unknown service_id" in e for e in errs))

    def test_rejects_cross_check_mismatch(self) -> None:
        broken = copy.deepcopy(self.data)
        for ef in broken["env_files"]:
            if ef["path"] == "stacks/caddy/.env":
                ef["keys"] = [{"name": "CADDY_BIND_IP", "classification": "config"}]
        errs = validate_data(broken)
        self.assertTrue(any("cross-check" in e for e in errs))

    def test_rejects_expires_before_issued(self) -> None:
        broken = copy.deepcopy(self.data)
        broken["nhis"][0]["issued_at"] = "1999-12-10"
        broken["nhis"][0]["expires_at"] = "1999-12-01"
        errs = validate_data(broken)
        self.assertTrue(any("precedes issued_at" in e for e in errs))

    def test_secret_scanner_detects_token_patterns(self) -> None:
        self.assertTrue(scan_for_secrets("token: ghp_" + "A" * 36))
        self.assertTrue(scan_for_secrets("token: github_pat_" + "a" * 30))
        self.assertTrue(
            scan_for_secrets("url: https://discord.com/api/" + "webhooks/123456789/abcdef123456")
        )
        self.assertTrue(scan_for_secrets("key: AKIA" + "1234567890ABCDEF"))

    def test_env_root_drift_detection(self) -> None:
        sample = {
            "env_files": [
                {
                    "host": "ubuntu-desktop",
                    "path": "stacks/caddy/.env",
                    "expected_mode": "0600",
                    "backed_up_to_b2": True,
                    "keys": [
                        {"name": "CADDY_BIND_IP", "classification": "config"},
                        {
                            "name": "CF_API_TOKEN",
                            "classification": "external_nhi",
                            "nhi_id": "nhi-caddy-cloudflare-dns",
                        },
                    ],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            stacks = Path(tmp) / "stacks"
            caddy_dir = stacks / "caddy"
            caddy_dir.mkdir(parents=True)
            env_path = caddy_dir / ".env"
            env_path.write_text("CADDY_BIND_IP=127.0.0.1\nCF_API_TOKEN=dummy\n", encoding="utf-8")
            os.chmod(env_path, 0o600)
            self.assertEqual(check_env_root_drift(sample, stacks), [])

            # Add an unregistered Shadow NHI key and insecure mode
            env_path.write_text(
                "CADDY_BIND_IP=127.0.0.1\nCF_API_TOKEN=dummy\nSHADOW_TOKEN=secret\n",
                encoding="utf-8",
            )
            os.chmod(env_path, 0o644)
            errs = check_env_root_drift(sample, stacks)
            self.assertTrue(any("SHADOW_TOKEN" in e for e in errs))
            self.assertTrue(any("mode=0644" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
