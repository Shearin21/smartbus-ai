"""Core real-time transit tracking, ST-GNN ETA state management, delay alerts & alternatives."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from config import GPS_STALE_SECONDS, SIGNIFICANT_ETA_SHIFT_MIN
from data.transit_network import (
    BUSES,
    EDGES,
    ROUTES,
    STOP_IDS,
    STOPS,
    match_gps_to_route,
)
from backend.db import DatabaseManager
from backend.schemas import DelayEventIn, GPSTelemetryIn, TrafficUpdateIn
from ml.predictor import ETAPredictor

UNVERIFIED_REASON_TEXT = "Delay reason unavailable (not verified by transport operator)"


class TransitTracker:
    """Thread-safe coordinator uniting GPS hardware telemetry, ST-GNN predictions, and alerts."""

    def __init__(self, db: DatabaseManager, predictor: ETAPredictor) -> None:
        self.db = db
        self.predictor = predictor
        self._lock = threading.RLock()
        self.bus_states: Dict[str, Dict[str, Any]] = {}
        # Tracks last notified ETA per (bus_id, stop_id) for dynamic shift detection
        self._baseline_etas: Dict[str, Dict[str, float]] = {}
        self._was_delayed: Dict[str, bool] = {}
        self._seed_initial_buses()

    def _seed_initial_buses(self) -> None:
        """Initialize each bus near its starting segment with initial ST-GNN ETAs."""
        now_ts = time.time()
        now_iso = datetime.now(timezone.utc).isoformat()
        for bus_id, bus in BUSES.items():
            route = ROUTES[bus.route_id]
            seg_idx = min(bus.initial_progress_idx, len(route.stop_ids) - 2)
            s_a = STOPS[route.stop_ids[seg_idx]]
            s_b = STOPS[route.stop_ids[seg_idx + 1]]
            frac = 0.35 if seg_idx > 0 else 0.15
            lat = s_a.lat + frac * (s_b.lat - s_a.lat)
            lon = s_a.lon + frac * (s_b.lon - s_a.lon)
            speed_kmh = 25.0

            self.bus_states[bus_id] = {
                "bus_id": bus.bus_id,
                "bus_number": bus.bus_number,
                "route_id": bus.route_id,
                "route_number": route.route_number,
                "route_name": route.name,
                "route_color": route.color,
                "direction": bus.direction,
                "device_id": bus.device_id,
                "hardware_type": bus.hardware_type,
                "capacity": bus.capacity,
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "speed_kmh": speed_kmh,
                "heading_deg": 45.0,
                "satellites": 0 if "ESP32" in bus.hardware_type else 9,
                "hdop": 1.2,
                "fix_valid": True,
                "gps_available": True,
                "source": "initial_schedule",
                "last_updated": now_iso,
                "last_updated_epoch": now_ts,
                "segment_index": seg_idx,
                "segment_fraction": frac,
                "current_stop_id": s_a.stop_id,
                "current_stop_name": s_a.name,
                "next_stop_id": s_b.stop_id,
                "next_stop_name": s_b.name,
                "off_route_km": 0.0,
                "upcoming_stops": [],
                "is_delayed": False,
                "delay_minutes": 0.0,
                "delay_reason": None,
                "delay_reason_verified": False,
                "alternative_buses": [],
            }
            self._recompute_bus_predictions(bus_id, emit_alerts=False)

    def _find_matching_delay_event(
        self, bus_id: str, route_id: str, upcoming_stop_ids: List[str]
    ) -> Optional[Dict[str, Any]]:
        """Return highest-priority active delay event affecting this bus, route, or upcoming stops."""
        events = self.db.get_active_delay_events()
        for ev in events:
            if ev["bus_id"] == bus_id:
                return ev
        for ev in events:
            if ev["route_id"] == route_id and ev["bus_id"] is None:
                return ev
        for ev in events:
            if ev["stop_id"] and ev["stop_id"] in upcoming_stop_ids:
                return ev
        return None

    def _recompute_bus_predictions(self, bus_id: str, emit_alerts: bool = True) -> List[Dict[str, Any]]:
        """Run ST-GNN prediction for a bus and detect delay alerts & significant ETA shifts."""
        state = self.bus_states[bus_id]
        route_id = state["route_id"]
        route = ROUTES[route_id]
        upcoming_ids = list(route.stop_ids[state["segment_index"] + 1 :])

        matched_event = self._find_matching_delay_event(bus_id, route_id, upcoming_ids)
        extra_delay_min = float(matched_event["extra_delay_minutes"]) if matched_event else 0.0

        pred = self.predictor.predict_route_etas(
            route_id=route_id,
            segment_index=state["segment_index"],
            segment_fraction=state["segment_fraction"],
            current_speed_kmh=state["speed_kmh"],
            extra_delay_minutes=extra_delay_min,
        )

        state["upcoming_stops"] = pred["upcoming_stops"]
        state["total_predicted_minutes"] = pred["total_predicted_minutes"]
        state["total_scheduled_minutes"] = pred["total_scheduled_minutes"]

        is_delayed = bool(pred["is_delayed"] or (matched_event is not None and extra_delay_min >= 2.0))
        delay_minutes = max(float(pred["delay_minutes"]), extra_delay_min)

        state["is_delayed"] = is_delayed
        state["delay_minutes"] = round(delay_minutes, 1)

        if is_delayed:
            if matched_event and bool(matched_event["verified"]):
                state["delay_reason"] = matched_event["reason"]
                state["delay_reason_verified"] = True
            else:
                state["delay_reason"] = UNVERIFIED_REASON_TEXT
                state["delay_reason_verified"] = False
        else:
            state["delay_reason"] = None
            state["delay_reason_verified"] = False

        generated_alerts: List[Dict[str, Any]] = []
        if emit_alerts:
            # 1) Check dynamic ETA shift (>= 2 min change) for upcoming stops
            prev_map = self._baseline_etas.setdefault(bus_id, {})
            for stop_eta in state["upcoming_stops"]:
                sid = stop_eta["stop_id"]
                curr_eta = float(stop_eta["eta_minutes"])
                if sid in prev_map:
                    diff = curr_eta - prev_map[sid]
                    if abs(diff) >= SIGNIFICANT_ETA_SHIFT_MIN:
                        direction_word = "increased" if diff > 0 else "improved"
                        sign = "+" if diff > 0 else ""
                        alert = self.db.insert_notification(
                            alert_type="DYNAMIC_ETA_SHIFT",
                            bus_id=bus_id,
                            route_id=route_id,
                            stop_id=sid,
                            title=f"ETA Updated: {bus_id} to {stop_eta['stop_name']}",
                            message=(
                                f"Arrival estimate {direction_word} from {round(prev_map[sid])} min "
                                f"to {stop_eta['eta_display_minutes']} min ({sign}{round(diff)} min)."
                            ),
                            reason=state["delay_reason"],
                            reason_verified=state["delay_reason_verified"],
                        )
                        generated_alerts.append(alert)
                        prev_map[sid] = curr_eta
                else:
                    prev_map[sid] = curr_eta

            # 2) Check transition into delayed state
            prev_delayed = self._was_delayed.get(bus_id, False)
            if is_delayed and not prev_delayed:
                reason_label = (
                    state["delay_reason"]
                    if state["delay_reason_verified"]
                    else UNVERIFIED_REASON_TEXT
                )
                next_name = state["next_stop_name"]
                alert = self.db.insert_notification(
                    alert_type="DELAY_ALERT",
                    bus_id=bus_id,
                    route_id=route_id,
                    stop_id=state["next_stop_id"],
                    title=f"Delay Alert: {bus_id} (Route {state['route_number']})",
                    message=(
                        f"{bus_id} approaching {next_name} is delayed by ~{round(delay_minutes)} min. "
                        f"Reason: {reason_label}."
                    ),
                    reason=reason_label,
                    reason_verified=state["delay_reason_verified"],
                )
                generated_alerts.append(alert)
            self._was_delayed[bus_id] = is_delayed
        else:
            # Initialize baseline ETAs quietly
            self._baseline_etas[bus_id] = {
                item["stop_id"]: float(item["eta_minutes"]) for item in state["upcoming_stops"]
            }
            self._was_delayed[bus_id] = is_delayed

        return generated_alerts

    def _compute_alternatives_for_bus(self, delayed_bus_id: str) -> List[Dict[str, Any]]:
        """Find next available buses travelling on the same route and their ETAs."""
        target = self.bus_states[delayed_bus_id]
        route_id = target["route_id"]
        target_next_stop = target["next_stop_id"]

        candidates: List[Dict[str, Any]] = []
        for other_id, other in self.bus_states.items():
            if other_id == delayed_bus_id or other["route_id"] != route_id:
                continue
            # Check upcoming stops this alternative bus will serve
            matching_stop = next(
                (s for s in other["upcoming_stops"] if s["stop_id"] == target_next_stop),
                None,
            )
            if not matching_stop and other["upcoming_stops"]:
                matching_stop = other["upcoming_stops"][0]

            if matching_stop:
                candidates.append(
                    {
                        "bus_id": other["bus_id"],
                        "bus_number": other["bus_number"],
                        "route_id": other["route_id"],
                        "direction": other["direction"],
                        "current_stop_name": other["current_stop_name"],
                        "target_stop_id": matching_stop["stop_id"],
                        "target_stop_name": matching_stop["stop_name"],
                        "eta_minutes": matching_stop["eta_minutes"],
                        "eta_display_minutes": matching_stop["eta_display_minutes"],
                        "is_delayed": other["is_delayed"],
                        "message": (
                            f"Alternative {other['bus_id']} ({other['bus_number']}) reaches "
                            f"{matching_stop['stop_name']} in {matching_stop['eta_display_minutes']} minutes"
                        ),
                    }
                )

        candidates.sort(key=lambda c: (c["is_delayed"], c["eta_minutes"]))
        return candidates

    def refresh_all_alternatives(self) -> None:
        with self._lock:
            for bus_id, state in self.bus_states.items():
                state["alternative_buses"] = self._compute_alternatives_for_bus(bus_id)

    def ingest_gps(self, payload: GPSTelemetryIn) -> Dict[str, Any]:
        """Process live GPS packet from ESP32 hardware, USB serial bridge, or simulator."""
        with self._lock:
            if payload.bus_id not in self.bus_states:
                raise KeyError(f"Unknown bus_id '{payload.bus_id}'")

            state = self.bus_states[payload.bus_id]
            now_iso = payload.timestamp or datetime.now(timezone.utc).isoformat()
            now_epoch = time.time()

            # Persist raw GPS packet to SQLite
            log_id = self.db.insert_gps(
                {
                    "bus_id": payload.bus_id,
                    "device_id": payload.device_id,
                    "lat": payload.lat,
                    "lon": payload.lon,
                    "speed_kmh": payload.speed_kmh,
                    "heading_deg": payload.heading_deg,
                    "satellites": payload.satellites,
                    "hdop": payload.hdop,
                    "fix_valid": payload.fix_valid,
                    "source": payload.source,
                    "timestamp": now_iso,
                }
            )

            if not payload.fix_valid:
                state["fix_valid"] = False
                state["satellites"] = payload.satellites
                state["hdop"] = payload.hdop
                state["source"] = payload.source
                state["last_updated"] = now_iso
                state["last_updated_epoch"] = now_epoch
                return {"bus": dict(state), "alerts": [], "gps_log_id": log_id}

            # Map-match GPS coordinates onto route graph
            matched = match_gps_to_route(payload.lat, payload.lon, state["route_id"])
            from_stop = STOPS[matched["from_stop_id"]]
            to_stop = STOPS[matched["to_stop_id"]]

            state.update(
                {
                    "device_id": payload.device_id,
                    "lat": round(payload.lat, 6),
                    "lon": round(payload.lon, 6),
                    "speed_kmh": round(payload.speed_kmh, 1),
                    "heading_deg": round(payload.heading_deg, 1),
                    "satellites": payload.satellites,
                    "hdop": round(payload.hdop, 2),
                    "fix_valid": True,
                    "gps_available": True,
                    "source": payload.source,
                    "last_updated": now_iso,
                    "last_updated_epoch": now_epoch,
                    "segment_index": matched["segment_index"],
                    "segment_fraction": matched["segment_fraction"],
                    "current_stop_id": from_stop.stop_id,
                    "current_stop_name": from_stop.name,
                    "next_stop_id": to_stop.stop_id,
                    "next_stop_name": to_stop.name,
                    "off_route_km": matched["off_route_km"],
                }
            )

            # Feed observed speed & implied congestion into the GNN spatial graph
            implied_cong = max(0.08, min(0.95, 1.0 - (payload.speed_kmh / 34.0)))
            self.predictor.update_traffic_state(
                stop_congestion_updates={
                    from_stop.stop_id: 0.7 * self.predictor.stop_congestion[from_stop.stop_id] + 0.3 * implied_cong
                },
                stop_speed_updates={from_stop.stop_id: max(payload.speed_kmh, 4.0)},
            )

            # If physical hardware button on ESP32 indicates a delay without a verified cause
            if payload.operator_button_delay:
                existing = [
                    e for e in self.db.get_active_delay_events() if e["bus_id"] == payload.bus_id
                ]
                if not existing:
                    self.db.create_delay_event(
                        bus_id=payload.bus_id,
                        route_id=state["route_id"],
                        stop_id=to_stop.stop_id,
                        reason="Hardware driver alert button pressed (cause unverified)",
                        extra_delay_minutes=5.0,
                        verified=False,
                        operator_name=f"Device {payload.device_id}",
                    )

            alerts = self._recompute_bus_predictions(payload.bus_id, emit_alerts=True)
            self.refresh_all_alternatives()
            return {"bus": dict(self.bus_states[payload.bus_id]), "alerts": alerts, "gps_log_id": log_id}

    def register_delay_event(self, event_in: DelayEventIn) -> Dict[str, Any]:
        with self._lock:
            created = self.db.create_delay_event(
                bus_id=event_in.bus_id,
                route_id=event_in.route_id,
                stop_id=event_in.stop_id,
                reason=event_in.reason,
                extra_delay_minutes=event_in.extra_delay_minutes,
                verified=event_in.verified,
                operator_name=event_in.operator_name,
            )
            if event_in.stop_id and event_in.stop_id in self.predictor.stop_congestion:
                self.predictor.update_traffic_state(
                    stop_congestion_updates={event_in.stop_id: 0.88},
                    stop_speed_updates={event_in.stop_id: 9.0},
                    force_snapshot=True,
                )

            all_alerts: List[Dict[str, Any]] = []
            for bus_id in self.bus_states:
                all_alerts.extend(self._recompute_bus_predictions(bus_id, emit_alerts=True))
            self.refresh_all_alternatives()
            return {"event": created, "alerts": all_alerts}

    def clear_delay_events(self, event_id: Optional[int] = None, bus_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            cleared = self.db.clear_delay_events(event_id=event_id, bus_id=bus_id)
            all_alerts: List[Dict[str, Any]] = []
            for bid in self.bus_states:
                all_alerts.extend(self._recompute_bus_predictions(bid, emit_alerts=True))
            self.refresh_all_alternatives()
            return {"cleared_count": cleared, "alerts": all_alerts}

    def apply_traffic_update(self, update: TrafficUpdateIn) -> Dict[str, Any]:
        with self._lock:
            if update.stop_id not in STOPS:
                raise KeyError(f"Unknown stop_id '{update.stop_id}'")
            spd_map = (
                {update.stop_id: update.observed_speed_kmh}
                if update.observed_speed_kmh is not None
                else None
            )
            self.predictor.update_traffic_state(
                stop_congestion_updates={update.stop_id: update.congestion_index},
                stop_speed_updates=spd_map,
                force_snapshot=True,
            )
            all_alerts: List[Dict[str, Any]] = []
            for bid in self.bus_states:
                all_alerts.extend(self._recompute_bus_predictions(bid, emit_alerts=True))
            self.refresh_all_alternatives()
            return {"stop_id": update.stop_id, "alerts": all_alerts}

    def list_buses(self) -> List[Dict[str, Any]]:
        with self._lock:
            now_epoch = time.time()
            self.refresh_all_alternatives()
            results = []
            for bus_id, state in self.bus_states.items():
                item = dict(state)
                age_sec = now_epoch - float(item.get("last_updated_epoch", now_epoch))
                item["gps_age_seconds"] = round(age_sec, 1)
                item["gps_stale"] = age_sec > GPS_STALE_SECONDS
                route = ROUTES[item["route_id"]]
                item["stops_served"] = [
                    {"stop_id": sid, "stop_name": STOPS[sid].name, "stop_code": STOPS[sid].code}
                    for sid in route.stop_ids
                ]
                results.append(item)
            return results

    def get_stop_arrivals(self, stop_id: str) -> Dict[str, Any]:
        with self._lock:
            if stop_id not in STOPS:
                raise KeyError(f"Unknown stop_id '{stop_id}'")
            stop = STOPS[stop_id]
            arrivals: List[Dict[str, Any]] = []

            for bus in self.list_buses():
                eta_entry = next(
                    (s for s in bus["upcoming_stops"] if s["stop_id"] == stop_id), None
                )
                if eta_entry:
                    # Find same-route alternatives reaching this exact stop
                    same_route_alts = []
                    for alt in self.bus_states.values():
                        if alt["bus_id"] == bus["bus_id"] or alt["route_id"] != bus["route_id"]:
                            continue
                        alt_eta = next(
                            (s for s in alt["upcoming_stops"] if s["stop_id"] == stop_id), None
                        )
                        if alt_eta:
                            same_route_alts.append(
                                {
                                    "bus_id": alt["bus_id"],
                                    "bus_number": alt["bus_number"],
                                    "eta_minutes": alt_eta["eta_minutes"],
                                    "eta_display_minutes": alt_eta["eta_display_minutes"],
                                    "is_delayed": alt["is_delayed"],
                                    "message": f"Alternative {alt['bus_id']} reaches {stop.name} in {alt_eta['eta_display_minutes']} minutes",
                                }
                            )
                    same_route_alts.sort(key=lambda a: (a["is_delayed"], a["eta_minutes"]))

                    arrivals.append(
                        {
                            "bus_id": bus["bus_id"],
                            "bus_number": bus["bus_number"],
                            "route_id": bus["route_id"],
                            "route_number": bus["route_number"],
                            "route_name": bus["route_name"],
                            "route_color": bus["route_color"],
                            "direction": bus["direction"],
                            "source": bus["source"],
                            "speed_kmh": bus["speed_kmh"],
                            "eta_minutes": eta_entry["eta_minutes"],
                            "eta_display_minutes": eta_entry["eta_display_minutes"],
                            "message": f"Your bus ({bus['bus_id']}) will reach your stop in {eta_entry['eta_display_minutes']} minutes",
                            "is_delayed": bus["is_delayed"],
                            "delay_minutes": bus["delay_minutes"],
                            "delay_reason": bus["delay_reason"],
                            "delay_reason_verified": bus["delay_reason_verified"],
                            "alternative_buses": same_route_alts,
                        }
                    )

            arrivals.sort(key=lambda x: x["eta_minutes"])
            return {
                "stop": {
                    "stop_id": stop.stop_id,
                    "name": stop.name,
                    "code": stop.code,
                    "lat": stop.lat,
                    "lon": stop.lon,
                    "zone": stop.zone,
                    "is_hub": stop.is_hub,
                    "congestion_index": round(self.predictor.stop_congestion.get(stop_id, 0.2), 3),
                },
                "arrivals": arrivals,
            }

    def get_graph_state(self) -> Dict[str, Any]:
        with self._lock:
            nodes = [
                {
                    "stop_id": s.stop_id,
                    "name": s.name,
                    "code": s.code,
                    "lat": s.lat,
                    "lon": s.lon,
                    "zone": s.zone,
                    "is_hub": s.is_hub,
                    "congestion_index": round(self.predictor.stop_congestion.get(s.stop_id, 0.2), 3),
                    "avg_speed_kmh": round(self.predictor.stop_speeds.get(s.stop_id, 25.0), 1),
                }
                for s in STOPS.values()
            ]
            edges = [
                {
                    "from_stop": e.from_stop,
                    "to_stop": e.to_stop,
                    "distance_km": e.distance_km,
                    "base_speed_kmh": e.base_speed_kmh,
                    "road_type": e.road_type,
                    "scheduled_minutes": round(e.scheduled_minutes, 2),
                }
                for e in EDGES
            ]
            return {
                "nodes": nodes,
                "edges": edges,
                "model_metrics": self.predictor.get_training_metrics(),
            }
