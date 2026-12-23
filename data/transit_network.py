"""Town bus network graph, stops, routes, buses, and spatial utilities.

The network models bus stops as graph nodes V and road/route connections as directed
edges E, enabling the Graph Neural Network to learn spatial traffic spillovers across
corridors and transfer hubs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class BusStop:
    stop_id: str
    name: str
    code: str
    lat: float
    lon: float
    zone: str
    is_hub: bool = False


@dataclass(frozen=True)
class RouteEdge:
    from_stop: str
    to_stop: str
    distance_km: float
    base_speed_kmh: float
    road_type: str  # "arterial", "highway", "market", "campus"

    @property
    def scheduled_minutes(self) -> float:
        return (self.distance_km / max(self.base_speed_kmh, 5.0)) * 60.0 + 0.75  # +45s avg dwell


@dataclass(frozen=True)
class BusRoute:
    route_id: str
    route_number: str
    name: str
    direction: str
    color: str
    stop_ids: Tuple[str, ...]
    description: str


@dataclass(frozen=True)
class BusVehicle:
    bus_id: str
    bus_number: str
    route_id: str
    direction: str
    device_id: str
    hardware_type: str  # e.g., "ESP32 + NEO-6M GPS" or "Simulated GPS Unit"
    capacity: int
    initial_progress_idx: int = 0


# 14 Town Bus Stops forming an interconnected municipal transit graph
STOPS: Dict[str, BusStop] = {
    "S01": BusStop("S01", "Central Bus Stand", "CBS", 11.0168, 76.9558, "Central", is_hub=True),
    "S02": BusStop("S02", "Town Hall Square", "THS", 11.0102, 76.9615, "Central"),
    "S03": BusStop("S03", "Railway Junction", "RJN", 11.0018, 76.9672, "South", is_hub=True),
    "S04": BusStop("S04", "Clock Tower Cross", "CTC", 11.0225, 76.9635, "Central", is_hub=True),
    "S05": BusStop("S05", "Gandhipuram Market", "GPM", 11.0285, 76.9710, "East", is_hub=True),
    "S06": BusStop("S06", "Polytechnic Gate", "PTG", 11.0332, 76.9824, "East"),
    "S07": BusStop("S07", "City General Hospital", "CGH", 11.0260, 76.9895, "East", is_hub=True),
    "S08": BusStop("S08", "University Campus", "UNC", 11.0398, 76.9962, "North-East"),
    "S09": BusStop("S09", "Lakshmimill Junction", "LMJ", 11.0175, 76.9845, "East"),
    "S10": BusStop("S10", "Tech Park Phase I", "TP1", 11.0215, 77.0040, "IT Corridor"),
    "S11": BusStop("S11", "Tech Park Phase II", "TP2", 11.0278, 77.0152, "IT Corridor"),
    "S12": BusStop("S12", "Medical College Gate", "MCG", 11.0095, 76.9932, "South-East"),
    "S13": BusStop("S13", "Botanical Garden", "BTG", 11.0042, 76.9805, "South"),
    "S14": BusStop("S14", "Riverfront Terminal", "RFT", 11.0138, 76.9472, "West"),
}

STOP_IDS: List[str] = list(STOPS.keys())
STOP_INDEX: Dict[str, int] = {sid: idx for idx, sid in enumerate(STOP_IDS)}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two GPS points."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _edge(u: str, v: str, base_speed_kmh: float, road_type: str) -> RouteEdge:
    su, sv = STOPS[u], STOPS[v]
    # Road distance is ~1.22x straight-line Haversine distance in urban grids
    dist_km = round(haversine_km(su.lat, su.lon, sv.lat, sv.lon) * 1.22, 3)
    return RouteEdge(u, v, dist_km, base_speed_kmh, road_type)


# Directed graph edges connecting stops along urban roads
EDGES: List[RouteEdge] = [
    # Route 101 Forward & Return corridor (Central -> Clock Tower -> Gandhipuram -> Polytechnic -> Hospital -> University)
    _edge("S01", "S04", 24.0, "arterial"),
    _edge("S04", "S05", 20.0, "market"),
    _edge("S05", "S06", 26.0, "arterial"),
    _edge("S06", "S07", 25.0, "arterial"),
    _edge("S07", "S08", 30.0, "campus"),
    _edge("S08", "S07", 30.0, "campus"),
    _edge("S07", "S06", 25.0, "arterial"),
    _edge("S06", "S05", 26.0, "arterial"),
    _edge("S05", "S04", 20.0, "market"),
    _edge("S04", "S01", 24.0, "arterial"),
    # Route 102 corridor (Riverfront -> Central -> Clock Tower -> Lakshmimill -> Tech Park I -> Tech Park II)
    _edge("S14", "S01", 28.0, "arterial"),
    _edge("S01", "S14", 28.0, "arterial"),
    _edge("S04", "S09", 25.0, "arterial"),
    _edge("S09", "S04", 25.0, "arterial"),
    _edge("S09", "S10", 32.0, "highway"),
    _edge("S10", "S09", 32.0, "highway"),
    _edge("S10", "S11", 34.0, "highway"),
    _edge("S11", "S10", 34.0, "highway"),
    # Route 103 corridor (Railway Junction -> Town Hall -> Central -> Lakshmimill -> Medical College -> Hospital)
    _edge("S03", "S02", 22.0, "market"),
    _edge("S02", "S03", 22.0, "market"),
    _edge("S02", "S01", 21.0, "market"),
    _edge("S01", "S02", 21.0, "market"),
    _edge("S01", "S09", 24.0, "arterial"),
    _edge("S09", "S01", 24.0, "arterial"),
    _edge("S09", "S12", 26.0, "arterial"),
    _edge("S12", "S09", 26.0, "arterial"),
    _edge("S12", "S07", 27.0, "arterial"),
    _edge("S07", "S12", 27.0, "arterial"),
    # Route 104 Ring Express (Railway Junction -> Botanical Garden -> Medical College -> Tech Park I -> Hospital -> Gandhipuram -> Clock Tower -> Town Hall -> Railway Junction)
    _edge("S03", "S13", 27.0, "arterial"),
    _edge("S13", "S12", 28.0, "arterial"),
    _edge("S12", "S10", 30.0, "highway"),
    _edge("S10", "S07", 26.0, "arterial"),
    _edge("S07", "S05", 22.0, "market"),
    _edge("S04", "S02", 21.0, "market"),
]

EDGE_MAP: Dict[Tuple[str, str], RouteEdge] = {(e.from_stop, e.to_stop): e for e in EDGES}


ROUTES: Dict[str, BusRoute] = {
    "R101-FWD": BusRoute(
        route_id="R101-FWD",
        route_number="101",
        name="Central - University Express",
        direction="Inbound to University Campus",
        color="#2563eb",
        stop_ids=("S01", "S04", "S05", "S06", "S07", "S08"),
        description="Connects Central Bus Stand to University Campus via Clock Tower, Market & City Hospital.",
    ),
    "R101-REV": BusRoute(
        route_id="R101-REV",
        route_number="101",
        name="University - Central Express",
        direction="Outbound to Central Bus Stand",
        color="#1d4ed8",
        stop_ids=("S08", "S07", "S06", "S05", "S04", "S01"),
        description="Return service from University Campus back to Central Bus Stand.",
    ),
    "R102-FWD": BusRoute(
        route_id="R102-FWD",
        route_number="102",
        name="Riverfront - Tech Park Corridor",
        direction="Eastbound to Tech Park Phase II",
        color="#059669",
        stop_ids=("S14", "S01", "S04", "S09", "S10", "S11"),
        description="Primary commuter route linking Riverfront & Central Stand to IT Tech Parks.",
    ),
    "R103-FWD": BusRoute(
        route_id="R103-FWD",
        route_number="103",
        name="Railway - Medical College Link",
        direction="Northbound to City Hospital",
        color="#d97706",
        stop_ids=("S03", "S02", "S01", "S09", "S12", "S07"),
        description="Connects Railway Junction through Town Hall and Medical College to City Hospital.",
    ),
    "R104-LOOP": BusRoute(
        route_id="R104-LOOP",
        route_number="104",
        name="Town Ring Express",
        direction="Clockwise Ring Loop",
        color="#7c3aed",
        stop_ids=("S03", "S13", "S12", "S10", "S07", "S05", "S04", "S02", "S03"),
        description="High-frequency circular route connecting South, IT Corridor, Hospital, and Central.",
    ),
}


BUSES: Dict[str, BusVehicle] = {
    "BUS-101A": BusVehicle(
        bus_id="BUS-101A",
        bus_number="TN-38-N-1011",
        route_id="R101-FWD",
        direction="Inbound to University Campus",
        device_id="HW-ESP32-01",
        hardware_type="ESP32 + NEO-6M GPS",
        capacity=52,
        initial_progress_idx=1,
    ),
    "BUS-101B": BusVehicle(
        bus_id="BUS-101B",
        bus_number="TN-38-N-1012",
        route_id="R101-FWD",
        direction="Inbound to University Campus",
        device_id="HW-ESP32-02",
        hardware_type="ESP32 + NEO-6M GPS",
        capacity=52,
        initial_progress_idx=0,
    ),
    "BUS-101C": BusVehicle(
        bus_id="BUS-101C",
        bus_number="TN-38-N-1013",
        route_id="R101-REV",
        direction="Outbound to Central Bus Stand",
        device_id="SIM-GPS-101C",
        hardware_type="Simulated GPS Telemetry",
        capacity=48,
        initial_progress_idx=1,
    ),
    "BUS-102A": BusVehicle(
        bus_id="BUS-102A",
        bus_number="TN-38-N-1021",
        route_id="R102-FWD",
        direction="Eastbound to Tech Park Phase II",
        device_id="SIM-GPS-102A",
        hardware_type="Simulated GPS Telemetry",
        capacity=56,
        initial_progress_idx=2,
    ),
    "BUS-102B": BusVehicle(
        bus_id="BUS-102B",
        bus_number="TN-38-N-1022",
        route_id="R102-FWD",
        direction="Eastbound to Tech Park Phase II",
        device_id="SIM-GPS-102B",
        hardware_type="Simulated GPS Telemetry",
        capacity=56,
        initial_progress_idx=0,
    ),
    "BUS-103A": BusVehicle(
        bus_id="BUS-103A",
        bus_number="TN-38-N-1031",
        route_id="R103-FWD",
        direction="Northbound to City Hospital",
        device_id="SIM-GPS-103A",
        hardware_type="Simulated GPS Telemetry",
        capacity=45,
        initial_progress_idx=2,
    ),
    "BUS-103B": BusVehicle(
        bus_id="BUS-103B",
        bus_number="TN-38-N-1032",
        route_id="R103-FWD",
        direction="Northbound to City Hospital",
        device_id="SIM-GPS-103B",
        hardware_type="Simulated GPS Telemetry",
        capacity=45,
        initial_progress_idx=0,
    ),
    "BUS-104A": BusVehicle(
        bus_id="BUS-104A",
        bus_number="TN-38-N-1041",
        route_id="R104-LOOP",
        direction="Clockwise Ring Loop",
        device_id="SIM-GPS-104A",
        hardware_type="Simulated GPS Telemetry",
        capacity=50,
        initial_progress_idx=2,
    ),
}


def get_edge(u: str, v: str) -> RouteEdge:
    """Return RouteEdge for (u, v) or synthesize a fallback edge from Haversine."""
    if (u, v) in EDGE_MAP:
        return EDGE_MAP[(u, v)]
    return _edge(u, v, 24.0, "arterial")


def build_normalized_adjacency() -> List[List[float]]:
    """Build symmetric normalized adjacency matrix A_hat = D^-0.5 (A + I) D^-0.5 for the stop graph."""
    n = len(STOP_IDS)
    adj = [[0.0] * n for _ in range(n)]
    for i in range(n):
        adj[i][i] = 1.0  # self-loop
    for edge in EDGES:
        u = STOP_INDEX[edge.from_stop]
        v = STOP_INDEX[edge.to_stop]
        # Weight inversely with distance so closer stops share stronger traffic coupling
        weight = 1.0 / max(edge.distance_km, 0.5)
        adj[u][v] = max(adj[u][v], weight)
        adj[v][u] = max(adj[v][u], weight)

    degrees = [sum(row) for row in adj]
    norm_adj = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if adj[i][j] > 0.0:
                norm_adj[i][j] = adj[i][j] / math.sqrt(degrees[i] * degrees[j])
    return norm_adj


def project_point_to_segment(
    plat: float, plon: float, alat: float, alon: float, blat: float, blon: float
) -> Tuple[float, float]:
    """Project GPS point P onto segment A->B, returning (fraction t in [0,1], distance_km)."""
    dx = blon - alon
    dy = blat - alat
    denom = dx * dx + dy * dy
    if denom < 1e-12:
        return 0.0, haversine_km(plat, plon, alat, alon)
    t = ((plon - alon) * dx + (plat - alat) * dy) / denom
    t = max(0.0, min(1.0, t))
    proj_lat = alat + t * dy
    proj_lon = alon + t * dx
    return t, haversine_km(plat, plon, proj_lat, proj_lon)


def match_gps_to_route(lat: float, lon: float, route_id: str) -> Dict[str, object]:
    """Snap live GPS coordinates onto a bus route's stop sequence.

    Returns the active segment index, fraction along that segment, current/next stop IDs,
    remaining distance on the current segment, and deviation distance from the route.
    """
    route = ROUTES[route_id]
    stops = route.stop_ids
    best_seg_idx = 0
    best_t = 0.0
    best_dist_km = float("inf")

    for idx in range(len(stops) - 1):
        s_a = STOPS[stops[idx]]
        s_b = STOPS[stops[idx + 1]]
        t, dist = project_point_to_segment(lat, lon, s_a.lat, s_a.lon, s_b.lat, s_b.lon)
        if dist < best_dist_km:
            best_dist_km = dist
            best_seg_idx = idx
            best_t = t

    from_stop = stops[best_seg_idx]
    to_stop = stops[best_seg_idx + 1]
    seg_edge = get_edge(from_stop, to_stop)
    remaining_seg_km = seg_edge.distance_km * (1.0 - best_t)

    return {
        "segment_index": best_seg_idx,
        "segment_fraction": round(best_t, 4),
        "from_stop_id": from_stop,
        "to_stop_id": to_stop,
        "remaining_segment_km": round(remaining_seg_km, 3),
        "off_route_km": round(best_dist_km, 3),
    }
