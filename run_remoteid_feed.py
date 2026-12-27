#!/usr/bin/env python3
"""
Standalone RemoteID listener.

Reads an ESP32-S3 RemoteID serial stream and publishes each valid JSON
message from the local calendar day to MQTT at:

  {MQTT_TOPIC}/aircraft/<hex>

This duplicates the core functionality of the Django management command
without importing Django (no settings/app side-effects).

Typical usage:
  python3 run_remoteid_feed.py

Or with explicit args:
  python3 run_remoteid_feed.py --port /dev/serial/by-id/... --baud 115200

Each published report is written to stdout as a CSV row. The first line is
the header: id,lat,lon,alt,iso,transport. Status messages go to stderr.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


try:
    from dotenv import load_dotenv
except ImportError:

    def load_dotenv(*_a, **_k):
        return False


def _env(name: str, default: str | None = None) -> str | None:
    v = os.getenv(name)
    if v is None:
        return default
    v = v.strip()
    # Handle values like MQTT_TOPIC="msh/MDRS"
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
        v = v[1:-1].strip()
    return v


def _env_truthy(name: str) -> bool:
    v = os.getenv(name)
    if v is None:
        return False
    v = v.strip().lower()
    return v not in ("", "0", "false", "no", "off")


def _normalize_topic_root(topic: str) -> str:
    """Match evalink mqtt subscriber topic layout (no leading/trailing slashes)."""
    return topic.strip().strip("/")


def _aircraft_topic(topic_root: str, hex_code: str) -> str:
    return f"{topic_root}/aircraft/{hex_code}"


def _env_or_cli(env_name: str, cli_value: str | None) -> tuple[str, str | None]:
    """Prefer dotenv/environment over CLI; return (value, ignored_cli_value_or_none)."""
    env_val = (_env(env_name) or "").strip()
    cli_val = (cli_value or "").strip()
    if env_val:
        ignored = cli_val if cli_val and cli_val != env_val else None
        return env_val, ignored
    return cli_val, None


def _location_from_message(message: dict) -> tuple[float | None, float | None, float | None]:
    """Return (lat, lon, alt) using RemoteID / aircraft field names."""
    lat = message.get("lat", message.get("latitude"))
    lon = message.get("lon", message.get("long", message.get("longitude")))
    alt = message.get("alt", message.get("altitude"))
    try:
        lat = float(lat) if lat is not None else None
    except (TypeError, ValueError):
        lat = None
    try:
        lon = float(lon) if lon is not None else None
    except (TypeError, ValueError):
        lon = None
    try:
        alt = float(alt) if alt is not None else None
    except (TypeError, ValueError):
        alt = None
    return lat, lon, alt


# Same zone as evalink.settings.TIME_ZONE and the campus default. The
# detector replays stored flights on boot; their iso values are the original
# detection times, not "now".
REMOTEID_LOCAL_TZ = "America/Denver"


def _local_zone():
    name = (_env("REMOTEID_TZ") or REMOTEID_LOCAL_TZ).strip() or REMOTEID_LOCAL_TZ
    try:
        return ZoneInfo(name)
    except Exception:
        return datetime.now().astimezone().tzinfo


def _parse_iso(value) -> datetime | None:
    """Parse a RemoteID iso timestamp. Z means UTC."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _is_detection_today(message: dict, tz=None) -> bool:
    """True when iso falls on today's date in tz.

    The firmware keeps old detections and emits them again after a serial
    connect resets the board. iso is when the drone was seen, so a replay
    is not today even though it arrives now.
    """
    detected = _parse_iso(message.get("iso") if isinstance(message, dict) else None)
    if detected is None:
        return False
    if tz is None:
        tz = _local_zone()
    return detected.astimezone(tz).date() == datetime.now(tz).date()


def _decode_uas_id(raw: str) -> str | None:
    """Decode a hex-encoded OpenDroneID UAS ID to its ASCII serial.

    This detector sends the 20-byte Basic ID as hex. DJI serials are ASCII
    and all start with 1581, so the hex form all starts with 31353831.
    """
    text = raw.strip()
    if len(text) < 16 or len(text) % 2 or re.fullmatch(r"[0-9A-Fa-f]+", text) is None:
        return None
    try:
        data = bytes.fromhex(text).rstrip(b"\x00")
    except ValueError:
        return None
    if len(data) < 8 or any(b < 32 or b > 126 for b in data):
        return None
    return data.decode("ascii")


def _aircraft_code(raw_id: str) -> str | None:
    """Identity used in the MQTT topic and on the map."""
    raw_id = raw_id.strip()
    if not raw_id:
        return None
    decoded = _decode_uas_id(raw_id)
    code = decoded if decoded else raw_id.upper()
    if re.fullmatch(r"[0-9A-Fa-f]+", raw_id) is None and decoded is None:
        return None
    if re.fullmatch(r"[A-Za-z0-9._:-]+", code) is None:
        return None
    return code


CSV_HEADER = ("id", "lat", "lon", "alt", "iso", "transport")


def _csv_cell(value) -> str:
    if value is None:
        return ""
    return str(value)


def _drone_csv_row(hex_code: str, message: dict) -> list[str]:
    """CSV fields matching CSV_HEADER for one published report."""
    lat, lon, alt = _location_from_message(message)
    iso = message.get("iso")
    if isinstance(iso, str):
        iso_text = iso.strip()
    elif iso is None:
        iso_text = ""
    else:
        iso_text = str(iso)
    if "transport" not in message or message.get("transport") is None:
        transport_text = ""
    else:
        transport = message.get("transport")
        transport_text = transport if isinstance(transport, str) else str(transport)
    return [hex_code, _csv_cell(lat), _csv_cell(lon), _csv_cell(alt), iso_text, transport_text]


def _write_csv_row(row) -> None:
    csv.writer(sys.stdout, lineterminator="\n").writerow(row)
    sys.stdout.flush()


def _normalize_serial_port(port: str) -> str:
    """On macOS, use /dev/cu.* for host-initiated reads (not /dev/tty.*)."""
    if sys.platform != "darwin" or "/dev/tty." not in port:
        return port
    cu = port.replace("/dev/tty.", "/dev/cu.", 1)
    if Path(cu).exists():
        return cu
    return port


# USB CDC glitches and brief unplugs raise SerialException from readline().
# Pause this long between reopen attempts so the device can re-enumerate.
SERIAL_RETRY_SECS = 2.0


def _open_serial(port: str, baud: int):
    """Open serial without toggling DTR/RTS (avoids ESP32 reset on connect)."""
    import serial as _serial

    ser = _serial.Serial()
    ser.port = port
    ser.baudrate = baud
    ser.timeout = 1
    ser.dsrdtr = False
    ser.rtscts = False
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


def _close_serial(ser) -> None:
    if ser is None:
        return
    try:
        ser.close()
    except Exception:
        pass


def _open_serial_with_retry(port: str, baud: int, serial_mod, announce: str):
    """Keep trying to open the serial port until it succeeds or Ctrl+C."""
    attempt = 0
    while True:
        try:
            ser = _open_serial(port, baud)
            if attempt:
                print(f"Serial port {port} is open @ {baud}", file=sys.stderr, flush=True)
            return ser
        except (serial_mod.SerialException, OSError) as e:
            attempt += 1
            print(
                f"{announce}: {e!r}; pausing {SERIAL_RETRY_SECS:.0f}s to retry "
                f"(attempt {attempt})",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(SERIAL_RETRY_SECS)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Listen to RemoteID serial and publish to MQTT")
    p.add_argument(
        "--port",
        dest="port",
        default=None,
        help="Serial port path (only used if REMOTEID_PORT is not set in .env / environment)",
    )
    p.add_argument(
        "--baud",
        dest="baud",
        type=int,
        default=None,
        help="Serial baud rate (default: 115200 or REMOTEID_BAUD if set)",
    )
    p.add_argument(
        "--topic-root",
        dest="topic_root",
        default=None,
        help="MQTT topic root (only used if MQTT_TOPIC is not set in .env / environment)",
    )

    p.add_argument(
        "--mqtt-server",
        dest="mqtt_server",
        default=None,
        help="MQTT broker hostname (defaults to MQTT_SERVER env var)",
    )
    p.add_argument(
        "--mqtt-port",
        dest="mqtt_port",
        type=int,
        default=None,
        help="MQTT broker port (defaults to MQTT_PORT or 1883)",
    )
    p.add_argument(
        "--mqtt-keepalive",
        dest="mqtt_keepalive",
        type=int,
        default=None,
        help="MQTT keepalive seconds (defaults to MQTT_KEEPALIVE or 60)",
    )
    p.add_argument(
        "--mqtt-user",
        dest="mqtt_user",
        default=None,
        help="MQTT username (defaults to MQTT_USER env var)",
    )
    p.add_argument(
        "--mqtt-password",
        dest="mqtt_password",
        default=None,
        help="MQTT password (defaults to MQTT_PASSWORD env var)",
    )
    p.add_argument(
        "--mqtt-tls",
        dest="mqtt_tls",
        default=None,
        help="Enable MQTT TLS (overrides MQTT_TLS env var); any non-empty value enables it",
    )
    p.add_argument(
        "--verbose",
        action="store_true",
        help="Log non-JSON serial lines and skipped JSON (for debugging)",
    )
    return p.parse_args()


def main() -> int:
    # Load repo-root .env (this script lives in the repo root).
    repo_root = Path(__file__).resolve().parent
    load_dotenv(dotenv_path=repo_root / ".env")

    args = parse_args()

    env_port = (_env("REMOTEID_PORT") or "").strip()
    cli_port = (args.port or "").strip()
    port = env_port or cli_port
    if env_port and cli_port and env_port != cli_port:
        print(
            f"Using REMOTEID_PORT={env_port} from environment (--port {cli_port} ignored)",
            file=sys.stderr,
        )
    baud = args.baud
    if baud is None:
        baud = int(_env("REMOTEID_BAUD", "115200"))

    topic_root, ignored_topic = _env_or_cli("MQTT_TOPIC", args.topic_root)
    topic_root = _normalize_topic_root(topic_root)
    if ignored_topic:
        print(
            f'Using MQTT_TOPIC={topic_root!r} from environment (--topic-root {ignored_topic!r} ignored)',
            file=sys.stderr,
        )

    mqtt_server, ignored_server = _env_or_cli("MQTT_SERVER", args.mqtt_server)
    if ignored_server:
        print(
            f"Using MQTT_SERVER={mqtt_server!r} from environment (--mqtt-server ignored)",
            file=sys.stderr,
        )

    env_port = _env("MQTT_PORT")
    if env_port:
        mqtt_port = int(env_port.strip())
        if args.mqtt_port is not None and args.mqtt_port != mqtt_port:
            print(
                f"Using MQTT_PORT={mqtt_port} from environment (--mqtt-port ignored)",
                file=sys.stderr,
            )
    else:
        mqtt_port = args.mqtt_port or 1883

    env_keepalive = _env("MQTT_KEEPALIVE")
    if env_keepalive:
        mqtt_keepalive = int(env_keepalive.strip())
    else:
        mqtt_keepalive = args.mqtt_keepalive or 60

    env_user = _env("MQTT_USER")
    if env_user is not None:
        mqtt_user = env_user
        if args.mqtt_user is not None and args.mqtt_user != env_user:
            print("Using MQTT_USER from environment (--mqtt-user ignored)", file=sys.stderr)
    else:
        mqtt_user = args.mqtt_user

    env_password = _env("MQTT_PASSWORD")
    if env_password is not None:
        mqtt_password = env_password
    else:
        mqtt_password = args.mqtt_password

    if args.mqtt_tls is not None:
        mqtt_tls = bool(args.mqtt_tls)
    else:
        mqtt_tls = _env_truthy("MQTT_TLS")

    if not port:
        print("ERROR: Set REMOTEID_PORT or pass --port.", file=sys.stderr)
        return 2

    raw_port = port
    port = _normalize_serial_port(port)
    if port != raw_port:
        print(
            f"Using {port} (macOS call-out device; {raw_port} often receives no data)",
            file=sys.stderr,
        )
    if not topic_root:
        print("ERROR: Set MQTT_TOPIC in .env / environment or pass --topic-root.", file=sys.stderr)
        return 2
    if not mqtt_server:
        print("ERROR: Set MQTT_SERVER in environment.", file=sys.stderr)
        return 2

    try:
        import serial  # pyserial
    except ImportError:
        print("ERROR: pyserial is required. Install with: pip install pyserial", file=sys.stderr)
        return 2

    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        print("ERROR: paho-mqtt is required. Install with: pip install paho-mqtt", file=sys.stderr)
        return 2

    # Import-time networking is avoided; we connect only after env/args validation.
    publish_pattern = _aircraft_topic(topic_root, "<hex>")
    print(f"MQTT topic prefix from MQTT_TOPIC: {topic_root!r}", file=sys.stderr)
    print(
        f"Connecting to MQTT {mqtt_server}:{mqtt_port} (TLS enabled: {mqtt_tls})",
        file=sys.stderr,
    )
    client = mqtt.Client()
    if mqtt_tls:
        client.tls_set()
    if mqtt_user or mqtt_password:
        client.username_pw_set(username=mqtt_user, password=mqtt_password)

    try:
        client.connect(mqtt_server, mqtt_port, mqtt_keepalive)
    except Exception as e:
        print(f"ERROR: MQTT connect failed: {e!r}", file=sys.stderr)
        return 1

    client.loop_start()

    for _ in range(50):
        if client.is_connected():
            break
        time.sleep(0.1)
    if not client.is_connected():
        print("ERROR: MQTT broker did not acknowledge connection in time.", file=sys.stderr)
        client.loop_stop()
        return 1
    print(f"MQTT connected; will publish to {publish_pattern}", file=sys.stderr)

    local_tz = _local_zone()
    print(f"Publishing drones whose iso date is today in {local_tz}", file=sys.stderr)

    verbose = args.verbose
    skipped_other_days = 0
    ser = None

    try:
        ser = _open_serial_with_retry(
            port,
            baud,
            serial,
            announce=f"Cannot open serial port {port}",
        )
        print(f"Listening for RemoteID on {port} @ {baud}", file=sys.stderr)
        _write_csv_row(CSV_HEADER)
        while True:
            try:
                raw = ser.readline()
            except (serial.SerialException, OSError) as e:
                print(
                    f"\nSerial read failed on {port}: {e!r}; pausing to retry",
                    file=sys.stderr,
                    flush=True,
                )
                _close_serial(ser)
                ser = None
                time.sleep(SERIAL_RETRY_SECS)
                ser = _open_serial_with_retry(
                    port,
                    baud,
                    serial,
                    announce=f"Cannot reopen serial port {port}",
                )
                print(f"Listening for RemoteID on {port} @ {baud}", file=sys.stderr, flush=True)
                continue
            if not raw:
                continue

            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            # Firmware emits debug lines; README says only JSON lines start with "{"
            if not line.lstrip().startswith("{"):
                if verbose:
                    print(f"[serial] {line}", file=sys.stderr, flush=True)
                continue
            if line.lstrip() != line:
                line = line.lstrip()

            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                if verbose:
                    print(f"[skip] bad JSON: {line[:200]}", file=sys.stderr, flush=True)
                continue

            if not isinstance(message, dict):
                if verbose:
                    print(f"[skip] JSON is not an object", file=sys.stderr, flush=True)
                continue

            raw_id = str(message.get("ID") or "").strip()
            hex_code = _aircraft_code(raw_id)
            if not hex_code:
                if verbose:
                    print(f'[skip] invalid ID: "{raw_id}"', file=sys.stderr, flush=True)
                continue
            if not _is_detection_today(message, tz=local_tz):
                skipped_other_days += 1
                if verbose or skipped_other_days == 1 or skipped_other_days % 50 == 0:
                    today = datetime.now(local_tz).date().isoformat()
                    print(
                        f"Skipping {hex_code}: iso {message.get('iso')!r} is not {today} "
                        f"({skipped_other_days} skipped)",
                        file=sys.stderr,
                        flush=True,
                    )
                continue

            topic = _aircraft_topic(topic_root, hex_code)

            payload = dict(message)
            payload["source"] = "remoteid"
            # Map popup prefers flight over the raw aircraft key.
            payload["flight"] = hex_code
            client.publish(topic, json.dumps(payload, separators=(",", ":")))

            _write_csv_row(_drone_csv_row(hex_code, message))
    except KeyboardInterrupt:
        print("Stopping RemoteID feed.", file=sys.stderr)
    finally:
        _close_serial(ser)
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

