"""Pydantic schemas for Smart Bus GPS Telemetry, ETA Predictions, and Operator Events."""

from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


class GPSTelemetryIn(BaseModel):
    bus_id: str = Field(..., description="Registered bus identifier, e.g. BUS-101A")
    device_id: str = Field(default="HW-ESP32-01", description="Hardware GPS tracker ID")
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    speed_kmh: float = Field(default=0.0, ge=0.0, le=140.0)
    heading_deg: float = Field(default=0.0, ge=0.0, le=360.0)
    satellites: int = Field(default=0, ge=0, le=64)
    hdop: float = Field(default=1.5, ge=0.0, le=99.9)
    fix_valid: bool = Field(default=True)
    source: str = Field(default="esp32_hardware", description="esp32_hardware | serial_bridge | simulator")
    timestamp: Optional[str] = Field(default=None, description="ISO-8601 UTC timestamp")
    operator_button_delay: bool = Field(
        default=False,
        description="True if driver pressed hardware delay/issue button on ESP32 unit",
    )


class DelayEventIn(BaseModel):
    bus_id: Optional[str] = Field(default=None, description="Specific bus affected")
    route_id: Optional[str] = Field(default=None, description="Route affected if route-wide")
    stop_id: Optional[str] = Field(default=None, description="Stop/corridor affected")
    reason: str = Field(
        ...,
        min_length=3,
        max_length=160,
        description="Verified reason e.g. 'Traffic congestion', 'Road closure', 'Vehicle-related issue'",
    )
    extra_delay_minutes: float = Field(default=5.0, ge=0.0, le=90.0)
    verified: bool = Field(default=True, description="Whether reason is verified by transport operator")
    operator_name: str = Field(default="Central Dispatch")


class ClearDelayEventIn(BaseModel):
    event_id: Optional[int] = None
    bus_id: Optional[str] = None


class TrafficUpdateIn(BaseModel):
    stop_id: str
    congestion_index: float = Field(..., ge=0.05, le=0.98)
    observed_speed_kmh: Optional[float] = Field(default=None, ge=3.0, le=55.0)
    source: str = Field(default="Traffic Sensor / Operator")
