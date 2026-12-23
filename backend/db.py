"""SQLite persistence for live GPS logs, delay events, notifications, and historical travel records."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import DB_PATH


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DatabaseManager:
    """Thread-safe SQLite helper for Smart Bus telemetry and events."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS gps_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bus_id TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    speed_kmh REAL NOT NULL,
                    heading_deg REAL NOT NULL,
                    satellites INTEGER NOT NULL,
                    hdop REAL NOT NULL,
                    fix_valid INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_gps_bus_time
                ON gps_telemetry(bus_id, recorded_at DESC);

                CREATE TABLE IF NOT EXISTS delay_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bus_id TEXT,
                    route_id TEXT,
                    stop_id TEXT,
                    reason TEXT NOT NULL,
                    extra_delay_minutes REAL NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 1,
                    operator_name TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_type TEXT NOT NULL,
                    bus_id TEXT NOT NULL,
                    route_id TEXT NOT NULL,
                    stop_id TEXT,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    reason TEXT,
                    reason_verified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    def insert_gps(self, payload: Dict[str, Any]) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO gps_telemetry (
                    bus_id, device_id, lat, lon, speed_kmh, heading_deg,
                    satellites, hdop, fix_valid, source, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["bus_id"],
                    payload["device_id"],
                    payload["lat"],
                    payload["lon"],
                    payload["speed_kmh"],
                    payload["heading_deg"],
                    payload["satellites"],
                    payload["hdop"],
                    1 if payload.get("fix_valid", True) else 0,
                    payload["source"],
                    payload.get("timestamp") or utc_now_iso(),
                ),
            )
            return int(cur.lastrowid)

    def get_recent_gps_logs(self, limit: int = 30, bus_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if bus_id:
                rows = conn.execute(
                    "SELECT * FROM gps_telemetry WHERE bus_id = ? ORDER BY id DESC LIMIT ?",
                    (bus_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM gps_telemetry ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def create_delay_event(
        self,
        bus_id: Optional[str],
        route_id: Optional[str],
        stop_id: Optional[str],
        reason: str,
        extra_delay_minutes: float,
        verified: bool,
        operator_name: str,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO delay_events (
                    bus_id, route_id, stop_id, reason, extra_delay_minutes,
                    verified, operator_name, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    bus_id,
                    route_id,
                    stop_id,
                    reason,
                    extra_delay_minutes,
                    1 if verified else 0,
                    operator_name,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM delay_events WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def get_active_delay_events(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM delay_events WHERE active = 1 ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def clear_delay_events(self, event_id: Optional[int] = None, bus_id: Optional[str] = None) -> int:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            if event_id is not None:
                cur = conn.execute(
                    "UPDATE delay_events SET active = 0, resolved_at = ? WHERE id = ? AND active = 1",
                    (now, event_id),
                )
            elif bus_id is not None:
                cur = conn.execute(
                    "UPDATE delay_events SET active = 0, resolved_at = ? WHERE bus_id = ? AND active = 1",
                    (now, bus_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE delay_events SET active = 0, resolved_at = ? WHERE active = 1",
                    (now,),
                )
            return cur.rowcount

    def insert_notification(
        self,
        alert_type: str,
        bus_id: str,
        route_id: str,
        stop_id: Optional[str],
        title: str,
        message: str,
        reason: Optional[str],
        reason_verified: bool,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO notifications (
                    alert_type, bus_id, route_id, stop_id, title, message,
                    reason, reason_verified, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert_type,
                    bus_id,
                    route_id,
                    stop_id,
                    title,
                    message,
                    reason,
                    1 if reason_verified else 0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def get_recent_notifications(self, limit: int = 25) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
