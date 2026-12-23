"""FastAPI application for Smart Bus Live Tracking and ST-GNN Arrival Time Prediction."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config import DEVICE_API_KEY, FRONTEND_DIR
from data.transit_network import ROUTES, STOPS
from backend.db import DatabaseManager
from backend.schemas import ClearDelayEventIn, DelayEventIn, GPSTelemetryIn, TrafficUpdateIn
from backend.tracking import TransitTracker
from ml.predictor import ETAPredictor


class ConnectionManager:
    """Manages active WebSocket passenger clients for real-time GPS & ETA broadcasts."""

    def __init__(self) -> None:
        self.active: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast(self, message: Dict[str, Any]) -> None:
        if not self.active:
            return
        stale: List[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.active.discard(ws)


db = DatabaseManager()
predictor = ETAPredictor(auto_train=True)
tracker = TransitTracker(db=db, predictor=predictor)
ws_manager = ConnectionManager()

app = FastAPI(
    title="Smart Bus Arrival Time Prediction (ST-GNN + Live GPS)",
    version="1.0.0",
    description="Real-time town bus GPS tracking, Graph Neural Network ETA prediction, delay notifications & alternative bus suggestions.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/v1/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "active_buses": len(tracker.bus_states),
        "total_stops": len(STOPS),
        "total_routes": len(ROUTES),
        "model_metrics": predictor.get_training_metrics(),
    }


@app.get("/api/v1/buses")
def get_buses(q: Optional[str] = Query(default=None, description="Search by bus, route, or stop")) -> Dict[str, Any]:
    buses = tracker.list_buses()
    if q:
        needle = q.strip().lower()
        buses = [
            b
            for b in buses
            if needle in b["bus_id"].lower()
            or needle in b["bus_number"].lower()
            or needle in b["route_number"].lower()
            or needle in b["route_name"].lower()
            or any(needle in s["stop_name"].lower() for s in b["stops_served"])
        ]
    return {"buses": buses}


@app.get("/api/v1/routes")
def get_routes() -> Dict[str, Any]:
    routes_out = []
    buses = tracker.list_buses()
    for route in ROUTES.values():
        stops_detail = [
            {
                "stop_id": sid,
                "name": STOPS[sid].name,
                "code": STOPS[sid].code,
                "lat": STOPS[sid].lat,
                "lon": STOPS[sid].lon,
                "zone": STOPS[sid].zone,
                "is_hub": STOPS[sid].is_hub,
            }
            for sid in route.stop_ids
        ]
        assigned_buses = [b["bus_id"] for b in buses if b["route_id"] == route.route_id]
        routes_out.append(
            {
                "route_id": route.route_id,
                "route_number": route.route_number,
                "name": route.name,
                "direction": route.direction,
                "color": route.color,
                "description": route.description,
                "stops": stops_detail,
                "assigned_buses": assigned_buses,
            }
        )
    return {"routes": routes_out}


@app.get("/api/v1/stops")
def get_stops() -> Dict[str, Any]:
    stops_out = [
        {
            "stop_id": s.stop_id,
            "name": s.name,
            "code": s.code,
            "lat": s.lat,
            "lon": s.lon,
            "zone": s.zone,
            "is_hub": s.is_hub,
            "congestion_index": round(predictor.stop_congestion.get(s.stop_id, 0.2), 3),
        }
        for s in STOPS.values()
    ]
    return {"stops": stops_out}


@app.get("/api/v1/stops/{stop_id}/arrivals")
def get_stop_arrivals(stop_id: str) -> Dict[str, Any]:
    try:
        return tracker.get_stop_arrivals(stop_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/graph")
def get_graph() -> Dict[str, Any]:
    return tracker.get_graph_state()


@app.get("/api/v1/notifications")
def get_notifications(limit: int = Query(default=25, ge=1, le=100)) -> Dict[str, Any]:
    return {
        "notifications": db.get_recent_notifications(limit=limit),
        "active_delay_events": db.get_active_delay_events(),
    }


@app.get("/api/v1/telemetry/logs")
def get_telemetry_logs(
    limit: int = Query(default=25, ge=1, le=200),
    bus_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    return {"logs": db.get_recent_gps_logs(limit=limit, bus_id=bus_id)}


@app.post("/api/v1/telemetry/gps")
async def ingest_gps_telemetry(
    payload: GPSTelemetryIn,
    x_device_key: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    # Enforce device key only when hardware header is explicitly supplied and mismatches
    if x_device_key is not None and x_device_key != DEVICE_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid X-Device-Key")
    try:
        result = tracker.ingest_gps(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await ws_manager.broadcast(
        {
            "type": "snapshot_update",
            "bus": result["bus"],
            "alerts": result["alerts"],
            "buses": tracker.list_buses(),
            "notifications": db.get_recent_notifications(limit=15),
        }
    )
    return {
        "status": "accepted",
        "gps_log_id": result["gps_log_id"],
        "bus_id": result["bus"]["bus_id"],
        "next_stop": result["bus"]["next_stop_name"],
        "is_delayed": result["bus"]["is_delayed"],
        "alerts_emitted": len(result["alerts"]),
    }


@app.post("/api/v1/events/delay")
async def create_delay_event(event: DelayEventIn) -> Dict[str, Any]:
    result = tracker.register_delay_event(event)
    await ws_manager.broadcast(
        {
            "type": "delay_update",
            "event": result["event"],
            "alerts": result["alerts"],
            "buses": tracker.list_buses(),
            "notifications": db.get_recent_notifications(limit=15),
        }
    )
    return result


@app.post("/api/v1/events/delay/clear")
async def clear_delay_event(body: ClearDelayEventIn) -> Dict[str, Any]:
    result = tracker.clear_delay_events(event_id=body.event_id, bus_id=body.bus_id)
    await ws_manager.broadcast(
        {
            "type": "delay_cleared",
            "cleared_count": result["cleared_count"],
            "alerts": result["alerts"],
            "buses": tracker.list_buses(),
            "notifications": db.get_recent_notifications(limit=15),
        }
    )
    return result


@app.post("/api/v1/traffic")
async def update_traffic(update: TrafficUpdateIn) -> Dict[str, Any]:
    try:
        result = tracker.apply_traffic_update(update)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await ws_manager.broadcast(
        {
            "type": "traffic_update",
            "stop_id": result["stop_id"],
            "alerts": result["alerts"],
            "buses": tracker.list_buses(),
            "notifications": db.get_recent_notifications(limit=15),
        }
    )
    return result


@app.websocket("/ws/live")
async def websocket_live(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        await ws.send_json(
            {
                "type": "initial_state",
                "buses": tracker.list_buses(),
                "notifications": db.get_recent_notifications(limit=15),
                "active_delay_events": db.get_active_delay_events(),
            }
        )
        while True:
            # Keep connection alive and handle optional client pings
            try:
                msg = await asyncio.wait_for(ws.receive_text(), timeout=25.0)
                if msg == "ping":
                    await ws.send_json({"type": "pong"})
            except asyncio.TimeoutError:
                await ws.send_json({"type": "heartbeat"})
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/manifest.webmanifest")
def serve_manifest() -> FileResponse:
    manifest_path = Path(FRONTEND_DIR) / "manifest.webmanifest"
    if not manifest_path.exists():
        raise HTTPException(status_code=404, detail="Manifest not found")
    return FileResponse(manifest_path, media_type="application/manifest+json")


@app.get("/sw.js")
def serve_service_worker() -> FileResponse:
    sw_path = Path(FRONTEND_DIR) / "sw.js"
    if not sw_path.exists():
        raise HTTPException(status_code=404, detail="Service worker not found")
    return FileResponse(sw_path, media_type="application/javascript")


@app.get("/")
def serve_frontend() -> FileResponse:
    index_path = Path(FRONTEND_DIR) / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not found")
    return FileResponse(index_path)
