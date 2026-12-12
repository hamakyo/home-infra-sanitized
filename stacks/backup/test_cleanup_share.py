#!/usr/bin/env python3
"""Unit tests for stacks/backup/cleanup_share.py."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from cleanup_share import (
    assert_mount_ready,
    delete_eligible_files,
    derive_share_archive_cfg,
    scan_share,
)


class CleanupShareTest(unittest.TestCase):
    def test_derive_cfg_strips_aws_credentials(self) -> None:
        cfg = {
            "AWS_ACCESS_KEY_ID": "should-be-removed",
            "AWS_SECRET_ACCESS_KEY": "should-be-removed",
            "RESTIC_PASSWORD": "test-password",
            "RESTIC_REPOSITORY": "s3:https://example.invalid/bucket/infra-db",
        }
        derived = derive_share_archive_cfg(cfg, repo_override=Path("/tmp/local-repo"))
        self.assertNotIn("AWS_ACCESS_KEY_ID", derived)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", derived)
        self.assertEqual(derived["RESTIC_REPOSITORY"], "/tmp/local-repo")
        self.assertEqual(derived["RESTIC_PASSWORD"], "test-password")

    def test_derive_cfg_rejects_placeholder_password(self) -> None:
        with self.assertRaises(ValueError):
            derive_share_archive_cfg({"RESTIC_PASSWORD": "replace-with-strong-random-password"})

    def test_scan_and_delete_respects_age_and_prunes_empty_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            share = Path(tmp) / "share"
            old_dir = share / "old-folder"
            new_dir = share / "new-folder"
            old_dir.mkdir(parents=True)
            new_dir.mkdir(parents=True)

            old_file = old_dir / "old.txt"
            old_file.write_text("old-content", encoding="utf-8")
            new_file = new_dir / "fresh.txt"
            new_file.write_text("fresh-content", encoding="utf-8")

            now = time.time()
            old_ts = now - (50 * 3600)
            os.utime(old_file, (old_ts, old_ts))

            all_entries, eligible = scan_share(share, min_age_hours=48.0, now_ts=now)
            self.assertEqual(len(all_entries), 2)
            self.assertEqual([e.path for e in eligible], [old_file])

            stats = delete_eligible_files(share, eligible)
            self.assertEqual(stats["deleted_files"], 1)
            self.assertEqual(stats["skipped_modified"], 0)
            self.assertEqual(stats["removed_dirs"], 1)
            self.assertFalse(old_file.exists())
            self.assertFalse(old_dir.exists())
            self.assertTrue(new_file.exists())
            self.assertTrue(share.exists())

    def test_toctou_skips_file_modified_during_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            share = Path(tmp) / "share"
            share.mkdir()
            target = share / "active.txt"
            target.write_text("v1", encoding="utf-8")
            now = time.time()
            old_ts = now - (72 * 3600)
            os.utime(target, (old_ts, old_ts))

            _, eligible = scan_share(share, min_age_hours=48.0, now_ts=now)
            self.assertEqual(len(eligible), 1)

            # Simulate user editing the file while restic backup was running.
            target.write_text("v2-updated", encoding="utf-8")

            stats = delete_eligible_files(share, eligible)
            self.assertEqual(stats["deleted_files"], 0)
            self.assertEqual(stats["skipped_modified"], 1)
            self.assertTrue(target.exists())
            self.assertEqual(target.read_text(encoding="utf-8"), "v2-updated")

    def test_unmounted_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mount = Path(tmp) / "not-a-mount"
            share = mount / "share"
            share.mkdir(parents=True)
            with self.assertRaises(RuntimeError):
                assert_mount_ready(mount, share, skip_mount_check=False)


if __name__ == "__main__":
    unittest.main()
