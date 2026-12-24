"""Shared configuration for the Smart Bus Arrival Time Prediction system."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
ML_DIR = BASE_DIR / "ml"
ARTIFACTS_DIR = ML_DIR / "artifacts"
FRONTEND_DIR = BASE_DIR / "frontend"

DB_PATH = DATA_DIR / "smart_bus.db"
MODEL_PATH = ARTIFACTS_DIR / "st_gnn_eta.pt"
METRICS_PATH = ARTIFACTS_DIR / "training_metrics.json"
HISTORICAL_CSV_PATH = DATA_DIR / "historical_travel_times.csv"

# Server & telemetry defaults (overridable via Render/env vars)
API_HOST = os.getenv("API_HOST", "0.0.0.0")
API_PORT = int(os.getenv("PORT", "8000"))
DEVICE_API_KEY = os.getenv("DEVICE_API_KEY", "smartbus-dev-key-2026")

# GNN / Deep Learning hyperparameters
SEQUENCE_LEN = 6          # Recent historical/window time steps per stop
NODE_FEATURE_DIM = 8      # Features per graph node (stop)
EDGE_FEATURE_DIM = 3      # Features per directed edge (distance_km, base_speed_kmh, road_type)
GNN_HIDDEN_DIM = 32
GRU_HIDDEN_DIM = 32
LEARNING_RATE = 0.003
TRAIN_EPOCHS = 65

# Operational thresholds
DELAY_THRESHOLD_MIN = 3.0            # Bus is flagged delayed if >= 3 min behind schedule
SIGNIFICANT_ETA_SHIFT_MIN = 2.0      # Notify passengers when ETA shifts by >= 2 min
GPS_STALE_SECONDS = 90               # Mark live GPS as stale if no packet within 90s
