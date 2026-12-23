"""USB Serial NMEA-to-HTTP Bridge for NEO-6M / Arduino GPS Hardware.

Reads raw NMEA 0183 sentences ($GPRMC / $GNRMC, $GPGGA / $GNGGA) over a USB COM port
(e.g., CP2102/FT232 USB-to-TTL + NEO-6M or Arduino Uno serial passthrough) and streams
live GPS JSON telemetry to the Smart Bus FastAPI backend.

Usage:
    python -m hardware.serial_gps_bridge --port COM4 --bus-id BUS-101A
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from typing import Dict, Optional

import requests

from config import DEVICE_API_KEY


def nmea_coord_to_decimal(coord_str: str, hemisphere: str) -> Optional[float]:
    """Convert NMEA DDMM.MMMM / DDDMM.MMMM string + N/S/E/W into signed decimal degrees."""
    if not coord_str or not hemisphere:
        return None
    try:
        val = float(coord_str)
    except ValueError:
        return None
    degrees = int(val // 100)
    minutes = val - (degrees * 100)
    decimal = degrees + (minutes / 60.0)
    if hemisphere in ("S", "W"):
        decimal = -decimal
    return round(decimal, 6)


def verify_nmea_checksum(sentence: str) -> bool:
    """Validate optional *XX XOR checksum on an NMEA sentence."""
    sentence = sentence.strip()
    if not sentence.startswith("$"):
        return False
    if "*" not in sentence:
        return True
    body, cs_hex = sentence[1:].split("*", 1)
    expected = 0
    for ch in body:
        expected ^= ord(ch)
    try:
        return expected == int(cs_hex[:2], 16)
    except ValueError:
        return False


def parse_nmea_sentence(sentence: str, state: Dict[str, object]) -> bool:
    """Update GPS state dict from $GPRMC/$GNRMC or $GPGGA/$GNGGA sentence.

    Returns True when a complete position update (RMC) has been parsed.
    """
    sentence = sentence.strip()
    if not verify_nmea_checksum(sentence):
        return False
    core = sentence[1:].split("*", 1)[0]
    parts = core.split(",")
    if not parts:
        return False

    talker_msg = parts[0]
    if talker_msg.endswith("GGA") and len(parts) >= 9:
        fix_q = int(parts[6] or 0)
        sats = int(parts[7] or 0)
        hdop = float(parts[8] or 99.9)
        state["satellites"] = sats
        state["hdop"] = hdop
        if fix_q > 0:
            lat = nmea_coord_to_decimal(parts[2], parts[3])
            lon = nmea_coord_to_decimal(parts[4], parts[5])
            if lat is not None and lon is not None:
                state["lat"] = lat
                state["lon"] = lon
                state["fix_valid"] = True
        return False

    if talker_msg.endswith("RMC") and len(parts) >= 9:
        status = parts[2]
        if status == "A":
            lat = nmea_coord_to_decimal(parts[3], parts[4])
            lon = nmea_coord_to_decimal(parts[5], parts[6])
            knots = float(parts[7] or 0.0)
            course = float(parts[8] or 0.0)
            if lat is not None and lon is not None:
                state["lat"] = lat
                state["lon"] = lon
                state["speed_kmh"] = round(knots * 1.852, 2)
                state["heading_deg"] = round(course, 1)
                state["fix_valid"] = True
        else:
            state["fix_valid"] = False
        return True

    return False


def run_serial_bridge(
    port: str,
    baud: int,
    bus_id: str,
    device_id: str,
    server_url: str,
    interval_sec: float,
) -> None:
    import serial  # pyserial

    gps_state: Dict[str, object] = {
        "lat": 0.0,
        "lon": 0.0,
        "speed_kmh": 0.0,
        "heading_deg": 0.0,
        "satellites": 0,
        "hdop": 99.9,
        "fix_valid": False,
    }
    last_post = 0.0
    print(f"[SerialBridge] Opening {port} @ {baud} baud -> {server_url} (bus={bus_id})")

    with serial.Serial(port, baudrate=baud, timeout=1.0) as ser:
        while True:
            raw_line = ser.readline().decode("ascii", errors="ignore").strip()
            if not raw_line:
                continue
            updated = parse_nmea_sentence(raw_line, gps_state)
            now = time.time()
            if updated and (now - last_post) >= interval_sec:
                last_post = now
                payload = {
                    "bus_id": bus_id,
                    "device_id": device_id,
                    "lat": gps_state["lat"],
                    "lon": gps_state["lon"],
                    "speed_kmh": gps_state["speed_kmh"],
                    "heading_deg": gps_state["heading_deg"],
                    "satellites": gps_state["satellites"],
                    "hdop": gps_state["hdop"],
                    "fix_valid": gps_state["fix_valid"],
                    "source": "serial_bridge",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                try:
                    resp = requests.post(
                        server_url,
                        json=payload,
                        headers={"X-Device-Key": DEVICE_API_KEY},
                        timeout=3.0,
                    )
                    print(
                        f"[POST {resp.status_code}] valid={payload['fix_valid']} "
                        f"lat={payload['lat']} lon={payload['lon']} spd={payload['speed_kmh']} km/h "
                        f"sats={payload['satellites']}"
                    )
                except requests.RequestException as exc:
                    print(f"[SerialBridge] POST error: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Stream live NMEA GPS over USB serial to Smart Bus API")
    parser.add_argument("--port", required=True, help="Serial COM port (e.g. COM4 or /dev/ttyUSB0)")
    parser.add_argument("--baud", type=int, default=9600, help="GPS baud rate (default: 9600)")
    parser.add_argument("--bus-id", default="BUS-101A", help="Target bus ID (default: BUS-101A)")
    parser.add_argument("--device-id", default="HW-USB-GPS-01", help="Hardware device identifier")
    parser.add_argument(
        "--server-url",
        default="http://127.0.0.1:8000/api/v1/telemetry/gps",
        help="Backend GPS ingestion endpoint",
    )
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between HTTP posts")
    args = parser.parse_args()

    run_serial_bridge(
        port=args.port,
        baud=args.baud,
        bus_id=args.bus_id,
        device_id=args.device_id,
        server_url=args.server_url,
        interval_sec=args.interval,
    )


if __name__ == "__main__":
    main()
