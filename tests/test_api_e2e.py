"""End-to-end tests for FastAPI Smart Bus endpoints, GPS telemetry, delays, and alternatives."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app, tracker
from config import DEVICE_API_KEY


client = TestClient(app)


def test_health_routes_stops_and_frontend() -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["total_stops"] == 14
    assert body["active_buses"] >= 8

    routes_res = client.get("/api/v1/routes")
    assert routes_res.status_code == 200
    assert len(routes_res.json()["routes"]) >= 5

    stops_res = client.get("/api/v1/stops/S07/arrivals")
    assert stops_res.status_code == 200
    arrivals = stops_res.json()["arrivals"]
    assert len(arrivals) >= 1
    assert "will reach your stop in" in arrivals[0]["message"]

    front = client.get("/")
    assert front.status_code == 200
    assert "SmartBus AI" in front.text

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.json()["display"] == "standalone"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "smartbus-shell" in sw.text


def test_hardware_gps_telemetry_and_delay_workflows() -> None:
    # Clear any prior test delays
    client.post("/api/v1/events/delay/clear", json={})

    # 1. Valid ESP32 hardware GPS telemetry packet
    resp = client.post(
        "/api/v1/telemetry/gps",
        headers={"X-Device-Key": DEVICE_API_KEY},
        json={
            "bus_id": "BUS-101A",
            "device_id": "HW-ESP32-01",
            "lat": 11.0225,
            "lon": 76.9635,
            "speed_kmh": 26.0,
            "heading_deg": 48.0,
            "satellites": 9,
            "hdop": 1.0,
            "fix_valid": True,
            "source": "esp32_hardware",
            "operator_button_delay": False,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "accepted"

    bus_101a = next(b for b in client.get("/api/v1/buses").json()["buses"] if b["bus_id"] == "BUS-101A")
    assert bus_101a["source"] == "esp32_hardware"
    assert bus_101a["satellites"] == 9

    # 2. Invalid device key is rejected
    bad_auth = client.post(
        "/api/v1/telemetry/gps",
        headers={"X-Device-Key": "wrong-key"},
        json={
            "bus_id": "BUS-101A",
            "lat": 11.0225,
            "lon": 76.9635,
            "fix_valid": True,
        },
    )
    assert bad_auth.status_code == 401

    # 3. Unverified delay event -> must NOT guess reason
    client.post(
        "/api/v1/events/delay",
        json={
            "bus_id": "BUS-101A",
            "reason": "Unknown slowdown",
            "extra_delay_minutes": 7.0,
            "verified": False,
            "operator_name": "Auto Monitor",
        },
    )
    bus_unverified = next(b for b in client.get("/api/v1/buses").json()["buses"] if b["bus_id"] == "BUS-101A")
    assert bus_unverified["is_delayed"] is True
    assert bus_unverified["delay_reason_verified"] is False
    assert "unavailable" in bus_unverified["delay_reason"].lower()
    # Alternative same-route bus (BUS-101B) should be suggested
    assert len(bus_unverified["alternative_buses"]) >= 1
    assert bus_unverified["alternative_buses"][0]["bus_id"] == "BUS-101B"

    # 4. Verified operator delay event -> must display exact verified reason
    client.post("/api/v1/events/delay/clear", json={"bus_id": "BUS-101A"})
    client.post(
        "/api/v1/events/delay",
        json={
            "bus_id": "BUS-101A",
            "reason": "Road closure near Gandhipuram",
            "extra_delay_minutes": 8.0,
            "verified": True,
            "operator_name": "Central Dispatch",
        },
    )
    bus_verified = next(b for b in client.get("/api/v1/buses").json()["buses"] if b["bus_id"] == "BUS-101A")
    assert bus_verified["is_delayed"] is True
    assert bus_verified["delay_reason_verified"] is True
    assert bus_verified["delay_reason"] == "Road closure near Gandhipuram"

    # Clean up
    client.post("/api/v1/events/delay/clear", json={})
    assert tracker.db.get_active_delay_events() == []
