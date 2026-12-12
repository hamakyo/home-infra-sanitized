#!/usr/bin/env python3
"""Safely invoke restic using stacks/backup/.env without shell metacharacter issues.

Usage:
  python3 stacks/backup/run_restic.py snapshots
  python3 stacks/backup/run_restic.py stats --mode raw-data
  python3 stacks/backup/run_restic.py restore latest --target /tmp/restore
  python3 stacks/backup/run_restic.py --fileserver snapshots
  python3 stacks/backup/run_restic.py --fileserver restore latest --target /tmp/restore-fileserver
  python3 stacks/backup/run_restic.py --share-archive snapshots
  python3 stacks/backup/run_restic.py --share-archive restore latest --target /tmp/restore-share
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from backup_fileserver import derive_fileserver_cfg
from backup_phase1_db import DEFAULT_ENV_FILE, build_restic_env, load_env_file, validate_restic_env
from cleanup_share import build_local_restic_env, derive_share_archive_cfg


def main() -> int:
    args = list(sys.argv[1:])
    mode = "infra"
    if args and args[0] == "--fileserver":
        mode = "fileserver"
        args = args[1:]
    elif args and args[0] == "--share-archive":
        mode = "share-archive"
        args = args[1:]

    cfg = load_env_file(DEFAULT_ENV_FILE)
    if mode == "share-archive":
        cfg = derive_share_archive_cfg(cfg)
        env = build_local_restic_env(cfg)
    else:
        validate_restic_env(cfg)
        if mode == "fileserver":
            cfg = derive_fileserver_cfg(cfg)
        env = build_restic_env(cfg)

    restic_bin = cfg.get("RESTIC_BIN") or str(Path.home() / ".local" / "bin" / "restic")
    os.execvpe(restic_bin, [restic_bin, *args], env)


if __name__ == "__main__":
    raise SystemExit(main())
