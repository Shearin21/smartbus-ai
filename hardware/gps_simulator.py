"""Multi-bus live GPS hardware telemetry simulator.

Moves town buses smoothly along their real stop-to-stop road paths and sends
real HTTP JSON telemetry packets to /api/v1/telemetry/gps. Use --exclude-bus
when running alongside physical ESP32 or USB Serial GPS hardware so the physical
device drives that bus while the rest of the town fleet remains live.
"""

from __future__ import annotations

import argparse
import math
import random
import time
from datetime import datetime, timezone
from typing import Dict, List, Set

import requests

from config import DEVICE_API_KEY
from data.transit_network import BUSES, ROUTES, STOPS, get_edge


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlon = math.radians(lon2 - lon1)
    p1, p2 = math.radians(lat1), math.radians(lat2)
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


class BusSimState:
    def __init__(self, bus_id: str) -> None:
        bus = BUSES[bus_id]
        self.bus = bus
        self.route = ROUTES[bus.route_id]
        self.seg_idx = min(bus.initial_progress_idx, len(self.route.stop_ids) - 2)
        self.frac = 0.35 if self.seg_idx > 0 else 0.12
        self.speed_kmh = random.uniform(22.0, 29.0)

    def step(self, dt_sec: float) -> Dict[str, object]:
        stops = self.route.stop_ids
        u = stops[self.seg_idx]
        v = stops[self.seg_idx + 1]
        edge = get_edge(u, v)

        # Realistic speed variation; if BUS-101A has simulated rush slowdown occasionally
        target_speed = edge.base_speed_kmh * random.uniform(0.82, 1.05)
        self.speed_kmh = 0.7 * self.speed_kmh + 0.3 * target_speed

        # Advance fraction along segment (with 2.5x demo time acceleration for snappy visualization)
        dist_traveled_km = (self.speed_kmh / 3600.0) * dt_sec * 2.5
        self.frac += dist_traveled_km / max(edge.distance_km, 0.2)

        if self.frac >= 1.0:
            self.frac -= 1.0
            self.seg_idx += 1
            if self.seg_idx >= len(stops) - 1:
                self.seg_idx = 0
                self.frac = 0.05

        s_a = STOPS[stops[self.seg_idx]]
        s_b = STOPS[stops[self.seg_idx + 1]]
        lat = s_a.lat + self.frac * (s_b.lat - s_a.lat) + random.uniform(-0.00004, 0.00004)
        lon = s_a.lon + self.frac * (s_b.lon - s_a.lon) + random.uniform(-0.00004, 0.00004)
        heading = _bearing_deg(s_a.lat, s_a.lon, s_b.lat, s_b.lon)

        return {
            "bus_id": self.bus.bus_id,
            "device_id": self.bus.device_id,
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "speed_kmh": round(self.speed_kmh, 1),
            "heading_deg": round(heading, 1),
            "satellites": random.randint(8, 12),
            "hdop": round(random.uniform(0.8, 1.4), 2),
            "fix_valid": True,
            "source": "simulator",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "operator_button_delay": False,
        }


def run_simulator(
    server_url: str = "http://127.0.0.1:8000/api/v1/telemetry/gps",
    interval_sec: float = 2.5,
    exclude_buses: Optional[Set[str]] = None,
) -> None:
    excluded = exclude_buses or set()
    sim_buses: List[BusSimState] = [
        BusSimState(bid) for bid in BUSES if bid not in excluded
    ]
    print(f"[GPS Simulator] Streaming {len(sim_buses)} buses every {interval_sec}s (excluded={sorted(excluded)})")
    session = requests.Session()
    headers = {"X-Device-Key": DEVICE_API_KEY}

    while True:
        loop_start = time.time()
        for sim in sim_buses:
            payload = sim.step(interval_sec)
            try:
                session.post(server_url, json=payload, headers=headers, timeout=2.5)
            except requests.RequestException:
                pass
        elapsed = time.time() - loop_start
        time.sleep(max(0.2, interval_sec - elapsed))


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Town Bus GPS Hardware Simulator")
    parser.add_argument(
        "--server-url",
        default="http://127.0.0.1:8000/api/v1/telemetry/gps",
        help="Backend GPS ingestion endpoint",
    )
    parser.add_argument("--interval", type=float, default=2.5, help="Update interval in seconds")
    parser.add_argument(
        "--exclude-bus",
        action="append",
        default=[],
        help="Bus ID driven by physical hardware (repeat flag for multiple)",
    )
    args = parser.parse_args()
    run_simulator(
        server_url=args.server_url,
        interval_sec=args.interval,
        exclude_buses=set(args.exclude_bus),
    )


if __name__ == "__main__":
    main()
