"""Historical transit dataset generator and spatio-temporal tensor builder.

Simulates realistic multi-day historical bus travel times across the town stop graph
with rush-hour peaks, spatial traffic spillover across adjacent stops, weather/incident
perturbations, and exports CSV records + PyTorch tensors for ST-GNN training.
"""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import torch

from config import HISTORICAL_CSV_PATH, SEQUENCE_LEN
from data.transit_network import (
    EDGES,
    STOP_IDS,
    STOP_INDEX,
    STOPS,
    build_normalized_adjacency,
)

ROAD_TYPE_CODE: Dict[str, float] = {
    "highway": 0.25,
    "campus": 0.45,
    "arterial": 0.65,
    "market": 0.90,
}


def build_node_feature_snapshot(
    hour_float: float,
    is_weekday: bool,
    stop_congestion: Dict[str, float],
    stop_speeds: Dict[str, float],
) -> np.ndarray:
    """Create (num_nodes, 8) node feature matrix for a single time slice."""
    sin_h = math.sin(2.0 * math.pi * hour_float / 24.0)
    cos_h = math.cos(2.0 * math.pi * hour_float / 24.0)
    wk = 1.0 if is_weekday else 0.0

    feats = np.zeros((len(STOP_IDS), 8), dtype=np.float32)
    for idx, sid in enumerate(STOP_IDS):
        s = STOPS[sid]
        cong = float(np.clip(stop_congestion.get(sid, 0.2), 0.0, 1.0))
        spd = float(np.clip(stop_speeds.get(sid, 24.0), 3.0, 50.0))
        feats[idx] = [
            (s.lat - 11.018) * 50.0,
            (s.lon - 76.975) * 50.0,
            1.0 if s.is_hub else 0.0,
            cong,
            spd / 40.0,
            sin_h,
            cos_h,
            wk,
        ]
    return feats


def build_edge_features(from_stop: str, to_stop: str, distance_km: float, base_speed_kmh: float, road_type: str) -> np.ndarray:
    """Create 3D feature vector for a directed route edge."""
    return np.array(
        [
            distance_km / 5.0,
            base_speed_kmh / 40.0,
            ROAD_TYPE_CODE.get(road_type, 0.6),
        ],
        dtype=np.float32,
    )


def build_bus_context(
    current_speed_kmh: float,
    remaining_fraction: float,
    hour_float: float,
) -> np.ndarray:
    """Create 4D live bus context vector."""
    sin_h = math.sin(2.0 * math.pi * hour_float / 24.0)
    cos_h = math.cos(2.0 * math.pi * hour_float / 24.0)
    return np.array(
        [
            float(np.clip(current_speed_kmh, 2.0, 55.0)) / 40.0,
            float(np.clip(remaining_fraction, 0.05, 1.0)),
            sin_h,
            cos_h,
        ],
        dtype=np.float32,
    )


def _rush_factor(hour_float: float, is_weekday: bool) -> float:
    """Smooth bimodal rush-hour curve peaking around 08:45 and 18:00."""
    morning = math.exp(-0.5 * ((hour_float - 8.75) / 1.4) ** 2)
    evening = math.exp(-0.5 * ((hour_float - 18.0) / 1.6) ** 2)
    base = 0.14 if is_weekday else 0.08
    scale = 0.68 if is_weekday else 0.35
    return float(np.clip(base + scale * max(morning, evening), 0.05, 0.95))


def generate_historical_dataset(
    num_time_steps: int = 420,
    seed: int = 42,
    save_csv: bool = True,
) -> Tuple[Dict[str, torch.Tensor], pd.DataFrame]:
    """Generate spatio-temporal graph sequence samples and historical CSV records."""
    rng = np.random.default_rng(seed)
    adj_np = np.array(build_normalized_adjacency(), dtype=np.float32)

    # Simulate continuous 15-minute intervals over ~4.4 days
    snapshots: List[np.ndarray] = []
    meta_hours: List[float] = []
    meta_weekdays: List[bool] = []
    congestion_timeline: List[Dict[str, float]] = []

    # Persistent spatial hotspot state (autoregressive + graph diffusion)
    prev_cong = np.full(len(STOP_IDS), 0.2, dtype=np.float32)
    hub_mask = np.array([1.25 if STOPS[sid].is_hub else 0.95 for sid in STOP_IDS], dtype=np.float32)

    for step in range(num_time_steps):
        total_hours = 6.0 + step * 0.25  # 15-minute step
        day_idx = int(total_hours // 24)
        hour_float = total_hours % 24.0
        is_weekday = (day_idx % 7) < 5

        rush = _rush_factor(hour_float, is_weekday)
        # Spatial diffusion from neighbors + temporal inertia + occasional localized incident
        spatial_neighbor_cong = adj_np @ prev_cong
        incident = np.zeros(len(STOP_IDS), dtype=np.float32)
        if rng.random() < 0.10:
            hot_node = int(rng.integers(0, len(STOP_IDS)))
            incident[hot_node] = float(rng.uniform(0.25, 0.48))

        noise = rng.normal(0.0, 0.04, size=len(STOP_IDS)).astype(np.float32)
        curr_cong = np.clip(
            0.38 * prev_cong + 0.32 * spatial_neighbor_cong + 0.30 * rush * hub_mask + incident + noise,
            0.05,
            0.98,
        )
        prev_cong = curr_cong

        stop_cong = {sid: float(curr_cong[i]) for i, sid in enumerate(STOP_IDS)}
        stop_speeds = {
            sid: float(np.clip(32.0 * (1.0 - 0.62 * curr_cong[i]) + rng.normal(0, 1.2), 6.0, 42.0))
            for i, sid in enumerate(STOP_IDS)
        }
        snapshots.append(build_node_feature_snapshot(hour_float, is_weekday, stop_cong, stop_speeds))
        meta_hours.append(hour_float)
        meta_weekdays.append(is_weekday)
        congestion_timeline.append(stop_cong)

    # Build supervised samples from step = SEQUENCE_LEN .. num_time_steps - 1
    node_seqs: List[np.ndarray] = []
    src_indices: List[int] = []
    dst_indices: List[int] = []
    edge_feats_list: List[np.ndarray] = []
    bus_ctxs: List[np.ndarray] = []
    targets: List[float] = []
    csv_rows: List[Dict[str, object]] = []

    for t in range(SEQUENCE_LEN, num_time_steps):
        seq_window = np.stack(snapshots[t - SEQUENCE_LEN : t], axis=0)  # (T, N, 8)
        hour_float = meta_hours[t]
        is_weekday = meta_weekdays[t]
        stop_cong = congestion_timeline[t]

        # Sample 8 edges per time step for balanced training coverage
        sampled_indices = rng.choice(len(EDGES), size=min(10, len(EDGES)), replace=False)
        for e_idx in sampled_indices:
            edge = EDGES[int(e_idx)]
            u_idx = STOP_INDEX[edge.from_stop]
            v_idx = STOP_INDEX[edge.to_stop]

            # Local + downstream congestion governs effective speed
            c_u = stop_cong[edge.from_stop]
            c_v = stop_cong[edge.to_stop]
            corr_cong = 0.45 * c_u + 0.55 * c_v
            road_penalty = ROAD_TYPE_CODE.get(edge.road_type, 0.6) * 0.22

            effective_speed = edge.base_speed_kmh * max(0.24, 1.0 - 0.62 * corr_cong - road_penalty)
            effective_speed = float(np.clip(effective_speed + rng.normal(0, 1.0), 5.0, 45.0))

            rem_frac = float(rng.choice([1.0, 1.0, 1.0, round(rng.uniform(0.25, 0.95), 2)]))
            dwell_min = (0.45 + 0.95 * c_v) if rem_frac > 0.8 else (0.35 + 0.6 * c_v)
            travel_min = (edge.distance_km * rem_frac / effective_speed) * 60.0 + dwell_min
            travel_min = float(max(0.45, travel_min + rng.normal(0, 0.22)))

            node_seqs.append(seq_window)
            src_indices.append(u_idx)
            dst_indices.append(v_idx)
            edge_feats_list.append(
                build_edge_features(edge.from_stop, edge.to_stop, edge.distance_km, edge.base_speed_kmh, edge.road_type)
            )
            bus_ctxs.append(build_bus_context(effective_speed, rem_frac, hour_float))
            targets.append(travel_min)

            if len(csv_rows) < 2500:
                csv_rows.append(
                    {
                        "time_step": t,
                        "hour_of_day": round(hour_float, 2),
                        "is_weekday": int(is_weekday),
                        "from_stop": edge.from_stop,
                        "to_stop": edge.to_stop,
                        "distance_km": edge.distance_km,
                        "road_type": edge.road_type,
                        "congestion_index": round(corr_cong, 3),
                        "remaining_fraction": rem_frac,
                        "observed_speed_kmh": round(effective_speed, 2),
                        "scheduled_min": round(edge.scheduled_minutes * rem_frac, 2),
                        "actual_travel_min": round(travel_min, 2),
                    }
                )

    df = pd.DataFrame(csv_rows)
    if save_csv:
        HISTORICAL_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(HISTORICAL_CSV_PATH, index=False)

    tensors = {
        "adj_norm": torch.tensor(adj_np, dtype=torch.float32),
        "node_seq": torch.tensor(np.stack(node_seqs), dtype=torch.float32),
        "src_idx": torch.tensor(src_indices, dtype=torch.long),
        "dst_idx": torch.tensor(dst_indices, dtype=torch.long),
        "edge_feats": torch.tensor(np.stack(edge_feats_list), dtype=torch.float32),
        "bus_ctx": torch.tensor(np.stack(bus_ctxs), dtype=torch.float32),
        "y": torch.tensor(targets, dtype=torch.float32),
    }
    return tensors, df
