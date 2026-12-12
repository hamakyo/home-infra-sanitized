#!/usr/bin/env python3
"""Unit tests for stacks/backup/restore_dr.py (stdlib only)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import restore_dr as rd


def parse_ansible_infra_stack_order(path: Path) -> tuple[str, ...]:
    """Extract infra_stack_order items from Ansible group_vars without external YAML deps."""
    items: list[str] = []
    in_block = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        if not in_block:
            if raw_line.strip() == "infra_stack_order:":
                in_block = True
            continue
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if not raw_line.startswith((" ", "\t")):
            break
        stripped = raw_line.strip()
        if stripped.startswith("- "):
            items.append(stripped[2:].strip().strip("'\""))
    return tuple(items)


class RestoreDrTest(unittest.TestCase):
    def test_stack_order_matches_ansible_infra_stack_order(self) -> None:
        group_vars = rd.REPO_ROOT / "ansible/inventory/group_vars/infra_hosts.yml"
        ansible_order = parse_ansible_infra_stack_order(group_vars)
        self.assertGreaterEqual(len(ansible_order), 8)
        self.assertEqual(rd.STACK_ORDER, ansible_order)
        for stack in rd.STACK_ORDER:
            self.assertTrue(
                (rd.REPO_ROOT / "stacks" / stack / "compose.yaml").is_file(),
                f"Missing compose.yaml for stack {stack}",
            )

    def test_resolve_under_blocks_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            good = rd.resolve_under(base, "stacks/caddy/.env", label="test")
            self.assertEqual(good, (base / "stacks/caddy/.env").resolve())
            for bad in ("../outside", "/etc/passwd", "stacks/../../etc/passwd", r"a\b", "", "."):
                with self.assertRaises(ValueError):
                    rd.resolve_under(base, bad, label="test")

    def test_tailscale_ip_regex(self) -> None:
        self.assertIsNotNone(rd.TAILSCALE_IP_RE.match("100.64.0.10"))
        self.assertIsNotNone(rd.TAILSCALE_IP_RE.match("100.64.0.20"))
        self.assertIsNotNone(rd.TAILSCALE_IP_RE.match("100." + "127.255.254"))
        for invalid in ("192.168.50.4", "100." + "63.0.1", "100." + "128.0.1", "10.0.0.1"):
            self.assertIsNone(rd.TAILSCALE_IP_RE.match(invalid))

    def test_allowed_env_rel_regex(self) -> None:
        for valid in (
            "stacks/caddy/.env",
            "stacks/data-platform/.env",
            "stacks/opencode/jobs/.env",
            "stacks/echo-dashboard/.env",
        ):
            self.assertIsNotNone(rd.ALLOWED_ENV_REL_RE.match(valid))
        for invalid in (
            ".env",
            "stacks/.env",
            "stacks/a/b/c/.env",
            "stacks/../.env",
            "ansible/.env",
        ):
            self.assertIsNone(rd.ALLOWED_ENV_REL_RE.match(invalid))


if __name__ == "__main__":
    unittest.main()
