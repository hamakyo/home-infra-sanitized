#!/usr/bin/env python3
"""Read room temperature & humidity from USB-connected Arduino UNO R3 (DHT11),
push to Zabbix Trapper + Infra DWH, and sync host status back to UNO LCD/RGB LED."""

from __future__ import annotations

import argparse
import fcntl
import glob
import json
import os
import statistics
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ZABBIX_CONTAINER = os.environ.get("ZABBIX_SERVER_CONTAINER", "zabbix-server")
ZABBIX_DB_CONTAINER = os.environ.get("ZABBIX_DB_CONTAINER", "zabbix-postgres")
ZABBIX_HOST = os.environ.get("ZABBIX_HOST", "ubuntu-desktop")
DWH_POSTGRES_CONTAINER = os.environ.get("DWH_POSTGRES_CONTAINER", "infra-dwh-postgres")
DWH_DB = os.environ.get("DWH_DB", "infra_dwh")
DWH_USER = os.environ.get("DWH_USER", "etl_writer")
DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "env-sensor"
DEFAULT_BAUD = 9600
DEFAULT_SAMPLES = 2
DEFAULT_TIMEOUT_SEC = 15.0

TEMP_MIN_C = -10.0
TEMP_MAX_C = 65.0
HUMIDITY_MIN_PCT = 0.0
HUMIDITY_MAX_PCT = 100.0
LED_NIGHT_START_HOUR = int(os.environ.get("ENV_LED_NIGHT_START_HOUR", "0"))
LED_NIGHT_END_HOUR = int(os.environ.get("ENV_LED_NIGHT_END_HOUR", "6"))


def discover_serial_port(explicit_port: str | None = None) -> str:
    """Resolve Arduino USB serial device path preferring stable /dev/serial/by-id symlinks."""
    if explicit_port:
        return explicit_port
    env_port = os.environ.get("ENV_SENSOR_PORT", "").strip()
    if env_port:
        return env_port
    by_id_matches = sorted(glob.glob("/dev/serial/by-id/usb-Arduino*"))
    if by_id_matches:
        return by_id_matches[0]
    acm_matches = sorted(glob.glob("/dev/ttyACM*"))
    if acm_matches:
        return acm_matches[0]
    raise FileNotFoundError("No Arduino serial port found under /dev/serial/by-id/usb-Arduino* or /dev/ttyACM*")


def parse_sensor_line(line: str) -> tuple[float, float] | None:
    """Parse and range-validate one JSON line from the Arduino DHT11 sketch."""
    stripped = line.strip()
    if not stripped or not stripped.startswith("{"):
        return None
    try:
        obj = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or obj.get("ok") is not True:
        return None
    temp = obj.get("temp_c")
    hum = obj.get("humidity_pct")
    if isinstance(temp, bool) or isinstance(hum, bool):
        return None
    if not isinstance(temp, (int, float)) or not isinstance(hum, (int, float)):
        return None
    temp_f = float(temp)
    hum_f = float(hum)
    if not (TEMP_MIN_C <= temp_f <= TEMP_MAX_C):
        return None
    if not (HUMIDITY_MIN_PCT <= hum_f <= HUMIDITY_MAX_PCT):
        return None
    return (temp_f, hum_f)


def aggregate_samples(samples: list[tuple[float, float]]) -> tuple[float, float]:
    """Compute rounded median temperature and humidity from valid samples."""
    if not samples:
        raise ValueError("No valid sensor samples collected")
    temp_med = round(statistics.median(s[0] for s in samples), 1)
    hum_med = round(statistics.median(s[1] for s in samples), 1)
    return (temp_med, hum_med)


def compute_infra_level(zabbix_problems: int, zabbix_max_severity: int, backup_status: str) -> int:
    """Compute RGB LED severity level (0=OK, 1=WARN, 2=CRIT) from Zabbix & backup state."""
    b_norm = backup_status.strip().lower()
    if zabbix_max_severity >= 3 or (b_norm not in ("ok", "unknown", "")):
        return 2
    if zabbix_problems > 0:
        return 1
    return 0


def _sanitize_lcd_field(text: str) -> str:
    cleaned = text.replace("|", "/").replace("\n", " ").replace("\r", " ")
    return cleaned[:16]


def is_led_night_mode(
    now_dt: datetime,
    start_hour: int = LED_NIGHT_START_HOUR,
    end_hour: int = LED_NIGHT_END_HOUR,
) -> bool:
    """Return True during the configured local-time night window [start_hour, end_hour)."""
    start = start_hour % 24
    end = end_hour % 24
    if start == end:
        return False
    hour = now_dt.hour
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def build_sync_command(
    infra_level: int,
    docker_running: int | None,
    load_1m: float | None,
    mem_pct: int | None,
    uptime_label: str,
    zabbix_problems: int | None,
    backup_status: str,
    sync_hhmm: str,
    night_mode: bool = False,
) -> str:
    """Build single-line SYNC command for Arduino LCD pages 2/3 and RGB LED."""
    lvl = max(0, min(2, int(infra_level)))
    dkr = "--" if docker_running is None else str(docker_running)
    load_str = "--" if load_1m is None else f"{load_1m:.2f}"
    mem_str = "--" if mem_pct is None else f"{mem_pct}%"
    zbx_str = "--" if zabbix_problems is None else str(zabbix_problems)
    b2_str = (backup_status.strip().upper() or "UNK")[:4]
    night_flag = 1 if night_mode else 0

    p1_l1 = _sanitize_lcd_field(f"DKR:{dkr} LD:{load_str}")
    p1_l2 = _sanitize_lcd_field(f"MEM:{mem_str} UP:{uptime_label}")
    p2_l1 = _sanitize_lcd_field(f"ZBX:{zbx_str} B2:{b2_str}")
    p2_l2 = _sanitize_lcd_field(f"SYNC {sync_hhmm} JST")
    return f"SYNC|{lvl}|{p1_l1}|{p1_l2}|{p2_l1}|{p2_l2}|{night_flag}\n"


def collect_host_summary() -> dict[str, object]:
    """Collect read-only local host, Docker, Zabbix problem, and B2 backup summary."""
    docker_running: int | None = None
    try:
        out = subprocess.run(
            ["docker", "ps", "-q"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
        docker_running = len([ln for ln in out.splitlines() if ln.strip()])
    except Exception:
        pass

    load_1m: float | None = None
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except Exception:
        pass

    mem_pct: int | None = None
    try:
        meminfo: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                meminfo[parts[0][:-1]] = int(parts[1])
        total = meminfo.get("MemTotal", 0)
        avail = meminfo.get("MemAvailable", 0)
        if total > 0:
            mem_pct = round(100.0 * (total - avail) / total)
    except Exception:
        pass

    uptime_label = "--"
    try:
        up_sec = int(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]))
        days = up_sec // 86400
        hours = (up_sec % 86400) // 3600
        uptime_label = f"{days}d" if days >= 1 else f"{hours}h"
    except Exception:
        pass

    zbx_problems: int | None = None
    zbx_max_sev = 0
    try:
        out = subprocess.run(
            [
                "docker",
                "exec",
                ZABBIX_DB_CONTAINER,
                "psql",
                "-U",
                "zabbix",
                "-d",
                "zabbix",
                "-At",
                "-c",
                "SELECT count(*), COALESCE(max(severity), 0) FROM problem WHERE r_eventid IS NULL;",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
        if "|" in out:
            c_str, s_str = out.split("|", 1)
            zbx_problems = int(c_str)
            zbx_max_sev = int(s_str)
    except Exception:
        pass

    backup_status = "unknown"
    try:
        out = subprocess.run(
            [
                "docker",
                "exec",
                DWH_POSTGRES_CONTAINER,
                "psql",
                "-U",
                "bi_reader",
                "-d",
                DWH_DB,
                "-At",
                "-c",
                "SELECT status FROM mart.mart_backup_compliance ORDER BY started_at DESC LIMIT 1;",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
        if out:
            backup_status = out
    except Exception:
        pass

    infra_level = compute_infra_level(
        zabbix_problems=zbx_problems or 0,
        zabbix_max_severity=zbx_max_sev,
        backup_status=backup_status,
    )
    return {
        "infra_level": infra_level,
        "docker_running": docker_running,
        "load_1m": load_1m,
        "mem_pct": mem_pct,
        "uptime_label": uptime_label,
        "zabbix_problems": zbx_problems,
        "zabbix_max_severity": zbx_max_sev,
        "backup_status": backup_status,
    }


def read_serial_samples_and_sync(
    port: str,
    baud: int = DEFAULT_BAUD,
    target_samples: int = DEFAULT_SAMPLES,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    sync_line: str | None = None,
) -> tuple[list[tuple[float, float]], bool]:
    """Open serial port, collect valid DHT11 JSON readings, and optionally push SYNC before closing."""
    import serial  # Lazy import so offline unit tests run without pyserial

    collected: list[tuple[float, float]] = []
    synced = False
    deadline = time.monotonic() + timeout_sec
    with serial.Serial(port, baud, timeout=2.0) as ser:
        # Flush stale pre-reset bytes so we only read fresh post-boot samples in loop()
        time.sleep(0.25)
        ser.reset_input_buffer()
        while len(collected) < target_samples and time.monotonic() < deadline:
            raw = ser.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace")
            parsed = parse_sensor_line(line)
            if parsed is not None:
                collected.append(parsed)

        if sync_line:
            time.sleep(0.05)
            data = sync_line.encode("ascii", errors="replace")
            for idx in range(0, len(data), 16):
                ser.write(data[idx : idx + 16])
                ser.flush()
                time.sleep(0.03)
            ack_deadline = time.monotonic() + 2.5
            while time.monotonic() < ack_deadline:
                raw = ser.readline()
                if not raw:
                    continue
                if '"sync":"ok"' in raw.decode("utf-8", errors="replace"):
                    synced = True
                    break
    return collected, synced


def build_zabbix_payload(items: dict[str, object], host: str = ZABBIX_HOST) -> str:
    """Format items as zabbix_sender -i - input lines."""
    lines: list[str] = []
    for key, val in items.items():
        if isinstance(val, str):
            safe_val = val.replace("\n", " ").replace("\r", " ").replace('"', "'")
            lines.append(f'{host} {key} "{safe_val}"')
        else:
            lines.append(f"{host} {key} {val}")
    return "\n".join(lines) + "\n"


def send_to_zabbix(items: dict[str, object], host: str = ZABBIX_HOST, container: str = ZABBIX_CONTAINER) -> str:
    payload = build_zabbix_payload(items, host=host)
    proc = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "zabbix_sender",
            "-z",
            "127.0.0.1",
            "-p",
            "10051",
            "-i",
            "-",
        ],
        input=payload,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _sql_quote(value: str) -> str:
    cleaned = value.replace("\x00", "").replace("\n", " ").replace("\r", " ")
    return "'" + cleaned.replace("'", "''") + "'"


def build_dwh_insert_sql(
    recorded_at: str,
    host: str,
    ok: bool,
    temp_c: float | None,
    humidity_pct: float | None,
    samples: int | None,
    message: str,
) -> str:
    """Build an idempotent INSERT statement for raw.room_env_readings."""
    temp_sql = "NULL" if temp_c is None else f"{float(temp_c):.1f}"
    hum_sql = "NULL" if humidity_pct is None else f"{float(humidity_pct):.1f}"
    samples_sql = "NULL" if samples is None else str(int(samples))
    ok_sql = "true" if ok else "false"
    return (
        "INSERT INTO raw.room_env_readings "
        "(recorded_at, host, ok, temp_c, humidity_pct, samples, message) VALUES ("
        f"{_sql_quote(recorded_at)}::timestamptz, {_sql_quote(host)}, {ok_sql}, "
        f"{temp_sql}, {hum_sql}, {samples_sql}, {_sql_quote(message[:240])}) "
        "ON CONFLICT (recorded_at) DO UPDATE SET "
        "ok = EXCLUDED.ok, temp_c = EXCLUDED.temp_c, humidity_pct = EXCLUDED.humidity_pct, "
        "samples = EXCLUDED.samples, message = EXCLUDED.message;\n"
    )


def write_to_dwh(
    sql: str,
    container: str = DWH_POSTGRES_CONTAINER,
    user: str = DWH_USER,
    db: str = DWH_DB,
) -> None:
    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-U",
            user,
            "-d",
            db,
            "-v",
            "ON_ERROR_STOP=1",
            "-q",
        ],
        input=sql,
        capture_output=True,
        text=True,
        check=True,
    )


def write_latest_state(state_file: Path, record: dict[str, object]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = state_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_file.replace(state_file)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read Arduino UNO R3 DHT11 over USB serial, send to Zabbix + DWH, and sync host status to LCD/LED.")
    parser.add_argument("--port", default=None, help="Override serial port path")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    parser.add_argument("--samples", type=int, default=DEFAULT_SAMPLES)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--dry-run", action="store_true", help="Read sensor only; do not write state, DWH, or send to Zabbix")
    parser.add_argument("--skip-dwh", action="store_true", help="Skip writing to infra_dwh PostgreSQL")
    parser.add_argument("--skip-sync", action="store_true", help="Skip pushing SYNC status back to Arduino LCD/LED")
    args = parser.parse_args()

    args.state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = args.state_dir / "env-sensor.lock"
    state_path = args.state_dir / "latest.json"

    with lock_path.open("w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        now_dt = datetime.now(timezone.utc).astimezone()
        now_iso = now_dt.isoformat(timespec="seconds")
        sync_hhmm = now_dt.strftime("%H:%M")
        night_mode = is_led_night_mode(now_dt)
        try:
            port = discover_serial_port(args.port)
            summary = collect_host_summary() if not args.skip_sync else None
            sync_line: str | None = None
            if summary is not None and not args.dry_run:
                sync_line = build_sync_command(
                    infra_level=int(summary["infra_level"]),
                    docker_running=summary["docker_running"],  # type: ignore[arg-type]
                    load_1m=summary["load_1m"],  # type: ignore[arg-type]
                    mem_pct=summary["mem_pct"],  # type: ignore[arg-type]
                    uptime_label=str(summary["uptime_label"]),
                    zabbix_problems=summary["zabbix_problems"],  # type: ignore[arg-type]
                    backup_status=str(summary["backup_status"]),
                    sync_hhmm=sync_hhmm,
                    night_mode=night_mode,
                )

            samples, synced = read_serial_samples_and_sync(
                port=port,
                baud=args.baud,
                target_samples=args.samples,
                timeout_sec=args.timeout,
                sync_line=sync_line,
            )
            temp_c, humidity_pct = aggregate_samples(samples)
            msg = f"OK samples={len(samples)} temp={temp_c}C humidity={humidity_pct}%"
            metrics: dict[str, object] = {
                "env.room.temperature_c": temp_c,
                "env.room.humidity_pct": humidity_pct,
                "env.sensor.status": 1,
                "env.sensor.message": msg,
            }
            record: dict[str, object] = {
                "ok": True,
                "timestamp": now_iso,
                "port": Path(port).name,
                "samples": len(samples),
                "temp_c": temp_c,
                "humidity_pct": humidity_pct,
                "lcd_synced": synced,
                "led_night_mode": night_mode,
            }
            if args.dry_run:
                print(json.dumps({"dry_run": True, **record, "metrics": metrics, "summary": summary}, ensure_ascii=False))
                return 0
            sender_out = send_to_zabbix(metrics)
            dwh_status = "skipped"
            if not args.skip_dwh:
                try:
                    sql = build_dwh_insert_sql(
                        recorded_at=now_iso,
                        host=ZABBIX_HOST,
                        ok=True,
                        temp_c=temp_c,
                        humidity_pct=humidity_pct,
                        samples=len(samples),
                        message=msg,
                    )
                    write_to_dwh(sql)
                    dwh_status = "ok"
                except Exception as dwh_exc:
                    dwh_status = f"error: {type(dwh_exc).__name__}: {dwh_exc}"
            write_latest_state(state_path, record)
            print(json.dumps({**record, "zabbix": sender_out, "dwh": dwh_status}, ensure_ascii=False))
            return 0
        except Exception as exc:
            err_msg = f"ERROR: {type(exc).__name__}: {exc}"
            err_metrics: dict[str, object] = {
                "env.sensor.status": 0,
                "env.sensor.message": err_msg[:240],
            }
            if not args.dry_run:
                try:
                    send_to_zabbix(err_metrics)
                except Exception:
                    pass
                if not args.skip_dwh:
                    try:
                        sql = build_dwh_insert_sql(
                            recorded_at=now_iso,
                            host=ZABBIX_HOST,
                            ok=False,
                            temp_c=None,
                            humidity_pct=None,
                            samples=0,
                            message=err_msg[:240],
                        )
                        write_to_dwh(sql)
                    except Exception:
                        pass
                write_latest_state(
                    state_path,
                    {"ok": False, "timestamp": now_iso, "error": err_msg[:240]},
                )
            print(json.dumps({"ok": False, "timestamp": now_iso, "error": err_msg}, ensure_ascii=False))
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
