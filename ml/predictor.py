"""Real-time ST-GNN inference service for bus stop ETA prediction."""

from __future__ import annotations

import json
import time
from collections import deque
from datetime import datetime
from typing import Deque, Dict, List, Optional

import numpy as np
import torch

from config import (
    DELAY_THRESHOLD_MIN,
    METRICS_PATH,
    MODEL_PATH,
    SEQUENCE_LEN,
)
from data.transit_network import (
    ROUTES,
    STOP_IDS,
    STOP_INDEX,
    STOPS,
    build_normalized_adjacency,
    get_edge,
)
from ml.dataset import (
    _rush_factor,
    build_bus_context,
    build_edge_features,
    build_node_feature_snapshot,
)
from ml.model import SpatioTemporalETAModel


class ETAPredictor:
    """Loads the trained ST-GNN model and predicts live stop-by-stop bus ETAs."""

    def __init__(self, auto_train: bool = True) -> None:
        if not MODEL_PATH.exists() and auto_train:
            from ml.train import train_and_save_model

            train_and_save_model(verbose=False)

        ckpt = torch.load(MODEL_PATH, map_location="cpu", weights_only=True)
        self.model = SpatioTemporalETAModel(
            num_nodes=ckpt["num_nodes"],
            node_feat_dim=ckpt["node_feat_dim"],
            edge_feat_dim=ckpt["edge_feat_dim"],
            bus_ctx_dim=4,
            gnn_hidden=ckpt["gnn_hidden"],
            gru_hidden=ckpt["gru_hidden"],
        )
        self.model.load_state_dict(ckpt["model_state_dict"])
        self.model.eval()

        self.adj_norm = torch.tensor(build_normalized_adjacency(), dtype=torch.float32)
        self.stop_congestion: Dict[str, float] = {sid: 0.22 for sid in STOP_IDS}
        self.stop_speeds: Dict[str, float] = {sid: 26.0 for sid in STOP_IDS}
        self.snapshot_window: Deque[np.ndarray] = deque(maxlen=SEQUENCE_LEN)
        self._last_snapshot_ts: float = 0.0
        self._seed_initial_window()

    def _current_time_context(self) -> tuple[float, bool]:
        now = datetime.now()
        hour_float = now.hour + now.minute / 60.0
        is_weekday = now.weekday() < 5
        return hour_float, is_weekday

    def _seed_initial_window(self) -> None:
        hour_float, is_weekday = self._current_time_context()
        base_rush = _rush_factor(hour_float, is_weekday)
        for sid in STOP_IDS:
            mult = 1.15 if STOPS[sid].is_hub else 0.9
            c = float(np.clip(base_rush * mult, 0.1, 0.85))
            self.stop_congestion[sid] = c
            self.stop_speeds[sid] = float(np.clip(32.0 * (1.0 - 0.55 * c), 10.0, 38.0))

        snap = build_node_feature_snapshot(
            hour_float, is_weekday, self.stop_congestion, self.stop_speeds
        )
        for _ in range(SEQUENCE_LEN):
            self.snapshot_window.append(snap.copy())
        self._last_snapshot_ts = time.time()

    def update_traffic_state(
        self,
        stop_congestion_updates: Optional[Dict[str, float]] = None,
        stop_speed_updates: Optional[Dict[str, float]] = None,
        force_snapshot: bool = False,
    ) -> None:
        """Update live stop congestion/speeds and advance the temporal graph window."""
        if stop_congestion_updates:
            for sid, val in stop_congestion_updates.items():
                if sid in self.stop_congestion:
                    self.stop_congestion[sid] = float(np.clip(val, 0.05, 0.98))
        if stop_speed_updates:
            for sid, spd in stop_speed_updates.items():
                if sid in self.stop_speeds:
                    # Exponential smoothing for observed speed around each stop
                    self.stop_speeds[sid] = 0.6 * self.stop_speeds[sid] + 0.4 * float(
                        np.clip(spd, 4.0, 50.0)
                    )

        now_ts = time.time()
        if force_snapshot or (now_ts - self._last_snapshot_ts) >= 5.0:
            hour_float, is_weekday = self._current_time_context()
            snap = build_node_feature_snapshot(
                hour_float, is_weekday, self.stop_congestion, self.stop_speeds
            )
            self.snapshot_window.append(snap)
            self._last_snapshot_ts = now_ts

    def get_training_metrics(self) -> Dict[str, object]:
        if METRICS_PATH.exists():
            return json.loads(METRICS_PATH.read_text(encoding="utf-8"))
        return {}

    def predict_route_etas(
        self,
        route_id: str,
        segment_index: int,
        segment_fraction: float,
        current_speed_kmh: float,
        extra_delay_minutes: float = 0.0,
    ) -> Dict[str, object]:
        """Predict ETAs (minutes) from current bus position to every upcoming stop on route."""
        route = ROUTES[route_id]
        stop_ids = route.stop_ids
        hour_float, _ = self._current_time_context()

        # Refresh window snapshot smoothly
        self.update_traffic_state()
        seq_tensor = torch.tensor(
            np.stack(list(self.snapshot_window), axis=0), dtype=torch.float32
        ).unsqueeze(0)  # (1, T, N, 8)

        with torch.no_grad():
            node_emb = self.model.encode_graph_sequence(seq_tensor, self.adj_norm)

            upcoming_stops: List[Dict[str, object]] = []
            cumulative_pred_min = 0.0
            cumulative_sched_min = 0.0

            # If bus is crawling or halted due to an incident, blend speed penalty responsibly
            eff_speed = max(float(current_speed_kmh), 5.0)
            low_speed_factor = 1.0
            if current_speed_kmh < 12.0:
                low_speed_factor = min(2.2, 16.0 / max(current_speed_kmh, 6.0))

            for idx in range(segment_index, len(stop_ids) - 1):
                u_stop = stop_ids[idx]
                v_stop = stop_ids[idx + 1]
                edge = get_edge(u_stop, v_stop)
                rem_frac = (1.0 - segment_fraction) if idx == segment_index else 1.0
                rem_frac = max(0.05, min(1.0, rem_frac))

                # For future segments, use expected downstream speed blended with current speed
                seg_speed = eff_speed if idx == segment_index else (0.4 * eff_speed + 0.6 * self.stop_speeds[u_stop])

                src_idx = torch.tensor([STOP_INDEX[u_stop]], dtype=torch.long)
                dst_idx = torch.tensor([STOP_INDEX[v_stop]], dtype=torch.long)
                edge_feats = torch.tensor(
                    build_edge_features(
                        edge.from_stop,
                        edge.to_stop,
                        edge.distance_km,
                        edge.base_speed_kmh,
                        edge.road_type,
                    ),
                    dtype=torch.float32,
                ).unsqueeze(0)
                bus_ctx = torch.tensor(
                    build_bus_context(seg_speed, rem_frac, hour_float),
                    dtype=torch.float32,
                ).unsqueeze(0)

                pred_seg_min = float(
                    self.model.predict_from_embeddings(
                        node_emb, src_idx, dst_idx, edge_feats, bus_ctx
                    ).item()
                )
                if idx == segment_index:
                    pred_seg_min *= low_speed_factor
                    # Add any verified operator/incident dwell delay on current segment
                    pred_seg_min += max(0.0, extra_delay_minutes)

                sched_seg_min = edge.scheduled_minutes * rem_frac
                cumulative_pred_min += pred_seg_min
                cumulative_sched_min += sched_seg_min

                eta_rounded = max(1, int(round(cumulative_pred_min)))
                stop_obj = STOPS[v_stop]
                upcoming_stops.append(
                    {
                        "stop_id": v_stop,
                        "stop_name": stop_obj.name,
                        "stop_code": stop_obj.code,
                        "eta_minutes": round(cumulative_pred_min, 1),
                        "eta_display_minutes": eta_rounded,
                        "scheduled_minutes": round(cumulative_sched_min, 1),
                        "segment_delay_minutes": round(max(0.0, pred_seg_min - sched_seg_min), 1),
                        "message": f"Your bus will reach {stop_obj.name} in {eta_rounded} minutes",
                    }
                )

        total_delay = max(0.0, cumulative_pred_min - cumulative_sched_min)
        # Also detect localized severe slowdown on the immediate next stop
        next_stop_delay = upcoming_stops[0]["segment_delay_minutes"] if upcoming_stops else 0.0
        effective_delay = max(total_delay, next_stop_delay + max(0.0, extra_delay_minutes))
        is_delayed = effective_delay >= DELAY_THRESHOLD_MIN

        return {
            "upcoming_stops": upcoming_stops,
            "total_predicted_minutes": round(cumulative_pred_min, 1),
            "total_scheduled_minutes": round(cumulative_sched_min, 1),
            "delay_minutes": round(effective_delay, 1),
            "is_delayed": is_delayed,
        }
