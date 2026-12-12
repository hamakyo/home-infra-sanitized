#!/usr/bin/env python3
"""Archive /mnt/files/share to a local restic repository, then clean up aged files.

Runs every other day via cron so /mnt/files/share stays tidy while allowing
point-in-time recovery of past files without sending temporary data to Backblaze B2.

Safety guarantees:
  - Refuses to run if /mnt/files is not mounted.
  - Strips AWS/B2 keys from the restic environment so local archive never touches B2.
  - Deletes eligible files ONLY after `restic backup` exits 0 with a valid snapshot ID.
  - Re-checks each file's (size, mtime_ns) before unlink (TOCTOU protection).
  - Never logs personal filenames; run logs record counts, byte totals, and snapshot ID only.
  - Enforces a local repository size cap before creating new backups.

Usage:
  python3 stacks/backup/cleanup_share.py --init
  python3 stacks/backup/cleanup_share.py --dry-run
  python3 stacks/backup/cleanup_share.py --backup-only
  python3 stacks/backup/cleanup_share.py
  python3 stacks/backup/cleanup_share.py --check
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import fnmatch
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from backup_phase1_db import (
    DEFAULT_ENV_FILE,
    JST,
    LOG_RETENTION_DAYS,
    STATE_DIR,
    dir_size_bytes,
    load_env_file,
    parse_snapshot_id,
    sanitize_text,
)

MOUNT_POINT = Path("/mnt/files")
SOURCE_DIR = Path("/mnt/files/share")
DEFAULT_REPO_DIR = Path.home() / ".local" / "share" / "home-infra" / "share-archive-restic"
RUNS_DIR = STATE_DIR / "runs-share-cleanup"
LOCK_FILE = STATE_DIR / "share-cleanup.lock"
BACKUP_TAG = "fileserver-share-archive"
EXCLUDES = (".DS_Store", "._*", "Thumbs.db", "desktop.ini")
DEFAULT_MIN_AGE_HOURS = 48.0
DEFAULT_KEEP_WITHIN = "30d"
DEFAULT_MAX_REPO_GIB = 10.0


@dataclass(frozen=True)
class FileEntry:
    path: Path
    size: int
    mtime_ns: int
    is_junk: bool


def derive_share_archive_cfg(
    cfg: dict[str, str], *, repo_override: Path | None = None
) -> dict[str, str]:
    """Build a local-only restic config using RESTIC_PASSWORD from stacks/backup/.env."""
    password = cfg.get("RESTIC_PASSWORD", "").strip()
    if not password or password.startswith("replace-with-"):
        raise ValueError("RESTIC_PASSWORD is unset or still a placeholder in .env")

    derived = dict(cfg)
    # Strip cloud credentials so this local archive can never talk to Backblaze B2.
    derived.pop("AWS_ACCESS_KEY_ID", None)
    derived.pop("AWS_SECRET_ACCESS_KEY", None)

    if repo_override is not None:
        repo_path = repo_override
    else:
        env_repo = derived.get("SHARE_ARCHIVE_RESTIC_REPOSITORY", "").strip()
        repo_path = Path(env_repo) if env_repo else DEFAULT_REPO_DIR

    derived["RESTIC_REPOSITORY"] = str(repo_path)
    return derived


def build_local_restic_env(cfg: dict[str, str]) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("AWS_ACCESS_KEY_ID", None)
    env.pop("AWS_SECRET_ACCESS_KEY", None)
    env["RESTIC_REPOSITORY"] = cfg["RESTIC_REPOSITORY"]
    env["RESTIC_PASSWORD"] = cfg["RESTIC_PASSWORD"]
    cache_dir = STATE_DIR / "restic-cache-share"
    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    env["RESTIC_CACHE_DIR"] = str(cache_dir)
    return env


def run_local_restic(
    cfg: dict[str, str], args: list[str], *, check: bool = True
) -> subprocess.CompletedProcess[str]:
    restic_bin = cfg.get("RESTIC_BIN") or str(Path.home() / ".local" / "bin" / "restic")
    return subprocess.run(
        [restic_bin, *args],
        env=build_local_restic_env(cfg),
        text=True,
        capture_output=True,
        check=check,
    )


def init_local_repo_if_needed(cfg: dict[str, str]) -> str:
    repo_dir = Path(cfg["RESTIC_REPOSITORY"])
    repo_dir.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (repo_dir / "config").is_file():
        os.chmod(repo_dir, 0o700)
        return "already_initialized"
    repo_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(repo_dir, 0o700)
    proc = run_local_restic(cfg, ["init"], check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"restic init failed (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
        )
    return "initialized"


def is_excluded(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in EXCLUDES)


def assert_mount_ready(mount_point: Path, source_dir: Path, *, skip_mount_check: bool = False) -> None:
    if not skip_mount_check and not os.path.ismount(str(mount_point)):
        raise RuntimeError(
            f"Mount point {mount_point} is not mounted; refusing to archive or clean share."
        )
    if not source_dir.is_dir():
        raise RuntimeError(f"Share directory does not exist: {source_dir}")


def scan_share(
    source_dir: Path, *, min_age_hours: float, now_ts: float | None = None
) -> tuple[list[FileEntry], list[FileEntry]]:
    """Return (all_regular_files, eligible_files_to_delete) under source_dir."""
    now = time.time() if now_ts is None else now_ts
    cutoff_sec = now - (min_age_hours * 3600.0)
    all_entries: list[FileEntry] = []
    eligible: list[FileEntry] = []

    for root, dirs, files in os.walk(source_dir, followlinks=False):
        dirs.sort()
        files.sort()
        for fname in files:
            fpath = Path(root) / fname
            try:
                st = fpath.lstat()
            except FileNotFoundError:
                continue
            if fpath.is_symlink() or not os.path.isfile(fpath):
                continue
            entry = FileEntry(
                path=fpath,
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                is_junk=is_excluded(fname),
            )
            all_entries.append(entry)
            if st.st_mtime <= cutoff_sec:
                eligible.append(entry)

    return all_entries, eligible


def delete_eligible_files(
    source_dir: Path, eligible: list[FileEntry]
) -> dict[str, int]:
    """Delete eligible files with TOCTOU checks, then prune empty subdirectories."""
    resolved_root = source_dir.resolve()
    deleted_files = 0
    deleted_bytes = 0
    skipped_modified = 0
    removed_dirs = 0

    for entry in eligible:
        try:
            resolved_target = entry.path.resolve(strict=False)
            resolved_target.relative_to(resolved_root)
        except ValueError:
            raise RuntimeError(f"Refusing to delete path outside share root: {entry.path}")

        try:
            st = entry.path.lstat()
        except FileNotFoundError:
            continue

        if entry.path.is_symlink():
            continue

        # TOCTOU protection: if the file was modified during backup, keep it.
        if st.st_mtime_ns != entry.mtime_ns or st.st_size != entry.size:
            skipped_modified += 1
            continue

        entry.path.unlink()
        deleted_files += 1
        deleted_bytes += entry.size

    # Prune empty directories bottom-up, never removing source_dir itself.
    for root, dirs, _files in os.walk(source_dir, topdown=False, followlinks=False):
        for dname in dirs:
            dpath = Path(root) / dname
            if dpath.is_symlink():
                continue
            try:
                dpath.rmdir()
                removed_dirs += 1
            except OSError:
                pass

    return {
        "deleted_files": deleted_files,
        "deleted_bytes": deleted_bytes,
        "skipped_modified": skipped_modified,
        "removed_dirs": removed_dirs,
    }


def prune_local_repo(cfg: dict[str, str], *, keep_within: str) -> None:
    proc = run_local_restic(
        cfg,
        [
            "forget",
            "--tag",
            BACKUP_TAG,
            "--keep-within",
            keep_within,
            "--prune",
        ],
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"restic forget --prune failed (rc={proc.returncode}): "
            f"{(proc.stderr or proc.stdout).strip()}"
        )


def write_run_log(record: dict[str, object], runs_dir: Path = RUNS_DIR) -> Path:
    runs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = dt.datetime.now(JST).strftime("%Y-%m-%d_%H%M%S")
    path = runs_dir / f"{stamp}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)

    cutoff = time.time() - LOG_RETENTION_DAYS * 86400
    for old in runs_dir.glob("*.json"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Archive /mnt/files/share to local restic and clean up aged files"
    )
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--mount-point", type=Path, default=MOUNT_POINT)
    parser.add_argument("--source-dir", type=Path, default=SOURCE_DIR)
    parser.add_argument("--repo-dir", type=Path, default=None)
    parser.add_argument("--min-age-hours", type=float, default=DEFAULT_MIN_AGE_HOURS)
    parser.add_argument("--keep-within", default=DEFAULT_KEEP_WITHIN)
    parser.add_argument("--max-repo-gib", type=float, default=DEFAULT_MAX_REPO_GIB)
    parser.add_argument("--init", action="store_true", help="Initialize local restic repo")
    parser.add_argument("--dry-run", action="store_true", help="Scan only; do not archive or delete")
    parser.add_argument(
        "--backup-only",
        action="store_true",
        help="Archive /mnt/files/share without deleting any files",
    )
    parser.add_argument("--no-prune", action="store_true", help="Skip restic forget --prune")
    parser.add_argument("--check", action="store_true", help="Run restic check (--read-data-subset=10%)")
    parser.add_argument(
        "--skip-mount-check",
        action="store_true",
        help="Skip os.path.ismount check (for isolated unit tests only)",
    )
    args = parser.parse_args(argv)

    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(STATE_DIR, 0o700)

    lock_fd = LOCK_FILE.open("w", encoding="utf-8")
    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Another cleanup_share.py instance is already running.", file=sys.stderr)
        return 2

    started_at = time.monotonic()
    secrets_to_mask: list[str] = []
    mode = (
        "init"
        if args.init
        else "check"
        if args.check
        else "dry-run"
        if args.dry_run
        else "backup-only"
        if args.backup_only
        else "archive-and-cleanup"
    )
    record: dict[str, object] = {
        "started_at_jst": dt.datetime.now(JST).isoformat(timespec="seconds"),
        "source": str(args.source_dir),
        "mode": mode,
        "min_age_hours": args.min_age_hours,
        "keep_within": args.keep_within,
        "max_repo_gib": args.max_repo_gib,
        "status": "unknown",
    }

    try:
        cfg = load_env_file(args.env_file)
        secrets_to_mask = [cfg.get("RESTIC_PASSWORD", "")]
        local_cfg = derive_share_archive_cfg(cfg, repo_override=args.repo_dir)
        repo_path = Path(local_cfg["RESTIC_REPOSITORY"])
        record["repository"] = str(repo_path)

        if args.init:
            state = init_local_repo_if_needed(local_cfg)
            record["status"] = "ok"
            record["init_state"] = state
            write_run_log(record)
            print(json.dumps(record, ensure_ascii=False))
            return 0

        if args.check:
            proc = run_local_restic(local_cfg, ["check", "--read-data-subset=10%"], check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"restic check failed (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
                )
            record["status"] = "ok"
            record["repo_bytes"] = dir_size_bytes(repo_path) if repo_path.exists() else 0
            record["duration_sec"] = round(time.monotonic() - started_at, 2)
            record["output"] = sanitize_text(proc.stdout.strip(), secrets_to_mask)
            write_run_log(record)
            print(json.dumps(record, ensure_ascii=False))
            return 0

        assert_mount_ready(args.mount_point, args.source_dir, skip_mount_check=args.skip_mount_check)
        all_entries, eligible = scan_share(args.source_dir, min_age_hours=args.min_age_hours)
        real_all = [e for e in all_entries if not e.is_junk]
        real_eligible = [e for e in eligible if not e.is_junk]

        record["total_files"] = len(real_all)
        record["total_bytes"] = sum(e.size for e in real_all)
        record["eligible_files"] = len(real_eligible)
        record["eligible_bytes"] = sum(e.size for e in real_eligible)
        record["repo_bytes_before"] = dir_size_bytes(repo_path) if repo_path.exists() else 0

        if args.dry_run:
            record["status"] = "ok"
            record["duration_sec"] = round(time.monotonic() - started_at, 2)
            write_run_log(record)
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0

        if not args.backup_only and not eligible:
            record["status"] = "ok"
            record["action"] = "noop"
            record["duration_sec"] = round(time.monotonic() - started_at, 2)
            write_run_log(record)
            print(json.dumps(record, ensure_ascii=False))
            return 0

        if args.backup_only and not real_all:
            record["status"] = "ok"
            record["action"] = "noop_empty"
            record["duration_sec"] = round(time.monotonic() - started_at, 2)
            write_run_log(record)
            print(json.dumps(record, ensure_ascii=False))
            return 0

        max_repo_bytes = int(args.max_repo_gib * (1024**3))
        if repo_path.exists() and dir_size_bytes(repo_path) > max_repo_bytes:
            if not args.no_prune:
                prune_local_repo(local_cfg, keep_within=args.keep_within)
            if dir_size_bytes(repo_path) > max_repo_bytes:
                raise RuntimeError(
                    f"Local share archive exceeds cap ({args.max_repo_gib} GiB); refusing to back up further."
                )

        backup_args = [
            "backup",
            "--json",
            "--tag",
            BACKUP_TAG,
            "--host",
            local_cfg.get("ZABBIX_HOST", "ubuntu-desktop"),
        ]
        for pat in EXCLUDES:
            backup_args.extend(["--exclude", pat])
        backup_args.append(str(args.source_dir))

        backup_proc = run_local_restic(local_cfg, backup_args, check=False)
        if backup_proc.returncode != 0:
            raise RuntimeError(
                f"restic backup failed (rc={backup_proc.returncode}): "
                f"{(backup_proc.stderr or backup_proc.stdout).strip()}"
            )

        snapshot_id = parse_snapshot_id(backup_proc.stdout)
        if not snapshot_id or snapshot_id == "unknown":
            raise RuntimeError("restic backup did not return a valid snapshot_id; refusing to delete files.")
        record["snapshot_id"] = snapshot_id

        if not args.backup_only:
            cleanup_stats = delete_eligible_files(args.source_dir, eligible)
            record.update(cleanup_stats)

        if not args.no_prune:
            prune_local_repo(local_cfg, keep_within=args.keep_within)
            record["pruned"] = True

        repo_bytes_after = dir_size_bytes(repo_path) if repo_path.exists() else 0
        record["repo_bytes_after"] = repo_bytes_after
        if repo_bytes_after > max_repo_bytes:
            record["capacity_warning"] = f"repo size exceeds {args.max_repo_gib} GiB after backup"

        record["status"] = "ok"
        record["duration_sec"] = round(time.monotonic() - started_at, 2)
        write_run_log(record)
        print(json.dumps(record, ensure_ascii=False))
        return 0

    except Exception as exc:
        err_msg = sanitize_text(str(exc), secrets_to_mask)
        record["status"] = "error"
        record["duration_sec"] = round(time.monotonic() - started_at, 2)
        record["error"] = err_msg
        write_run_log(record)
        print(json.dumps(record, ensure_ascii=False), file=sys.stderr)
        return 1

    finally:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fd.close()


if __name__ == "__main__":
    raise SystemExit(main())
