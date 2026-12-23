"""Unified launcher for Smart Bus Live Tracking & ST-GNN Arrival Time Prediction.

Starts:
  1. Trains the PyTorch ST-GNN model if weights are not yet generated.
  2. Launches the FastAPI + WebSocket server on http://127.0.0.1:8000.
  3. Optionally starts the background GPS simulator (with --exclude-bus for real ESP32/USB GPS hardware).
"""

from __future__ import annotations

import argparse
import threading
import time

import uvicorn

from config import API_HOST, API_PORT, MODEL_PATH
from ml.train import train_and_save_model


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Smart Bus Tracking & ST-GNN ETA Server")
    parser.add_argument("--host", default=API_HOST, help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=API_PORT, help="Bind port (default: 8000)")
    parser.add_argument("--no-sim", action="store_true", help="Disable background GPS simulator")
    parser.add_argument(
        "--exclude-bus",
        action="append",
        default=[],
        help="Exclude bus ID from simulator when driven by real ESP32 / Serial GPS hardware",
    )
    parser.add_argument("--retrain", action="store_true", help="Force retrain ST-GNN model on startup")
    args = parser.parse_args()

    if args.retrain or not MODEL_PATH.exists():
        print("[Startup] Training Spatio-Temporal Graph Neural Network (ST-GNN)...")
        metrics = train_and_save_model(verbose=True)
        print(f"[Startup] ST-GNN trained: val_MAE={metrics['best_val_mae_minutes']} min")

    if not args.no_sim:
        from hardware.gps_simulator import run_simulator

        def _delayed_sim() -> None:
            time.sleep(2.0)
            run_simulator(
                server_url=f"http://127.0.0.1:{args.port}/api/v1/telemetry/gps",
                interval_sec=2.5,
                exclude_buses=set(args.exclude_bus),
            )

        t = threading.Thread(target=_delayed_sim, daemon=True)
        t.start()

    print(f"[Startup] Serving SmartBus AI at http://127.0.0.1:{args.port}")
    uvicorn.run("backend.main:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
