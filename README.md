# Smart Bus Arrival Time Prediction Using Graph Neural Networks & Deep Learning (Software + Hardware)

A full-stack **Hardware + AI Software** town-bus live tracking and arrival-time prediction system.

## Architecture Overview

1. **Hardware GPS Layer (`hardware/`)**
   - **ESP32 + NEO-6M GPS Firmware** (`hardware/esp32_gps_tracker/esp32_gps_tracker.ino`): Reads live NMEA coordinates, speed, heading, satellites, and HDOP via `TinyGPS++`, posts JSON telemetry to `/api/v1/telemetry/gps`, buffers offline fixes when connectivity drops, and includes a physical driver delay alert switch (`GPIO 13`).
   - **USB Serial NMEA Bridge** (`hardware/serial_gps_bridge.py`): Streams NMEA sentences directly from a USB-to-TTL / Arduino + NEO-6M module over COM port to the backend.
   - **Multi-Bus GPS Simulator** (`hardware/gps_simulator.py`): Simulates live town fleet GPS trajectories alongside your physical hardware unit (`--exclude-bus BUS-101A`).

2. **Spatio-Temporal Graph Neural Network (`ml/`)**
   - **Graph Model**: Bus stops are nodes (`14` stops) and road/route connections are directed edges (`34` links) in `data/transit_network.py`.
   - **PyTorch ST-GNN (`ml/model.py`)**: 2-layer Graph Convolutional Network (`GraphConvLayer`) captures spatial traffic spillovers across adjacent stops, followed by a `GRU` temporal encoder over recent historical windows and an Edge MLP head to predict segment & stop ETAs.

3. **Real-Time Backend & Passenger Web App (`backend/`, `frontend/`)**
   - **FastAPI + WebSocket (`/ws/live`)**: Map-matches incoming GPS telemetry, runs ST-GNN inference, detects significant ETA shifts (`>= 2 min`), flags verified vs. unverified delay reasons (explicitly showing *"Delay reason unavailable"* when unverified), and recommends alternative same-route buses.
   - **Passenger Web Interface**: Interactive live street map (Leaflet) + toggleable **GNN Graph View**, bus/route/stop search, stop arrival board (`"Your bus will reach your stop in 5 minutes"`), delay alerts, alternative bus callouts, and a Hardware & GNN Operator Console.

---

## Quick Start

### 1. Train the ST-GNN Model
```powershell
python -m ml.train
```

### 2. Run the Complete Application (Server + Live Fleet Simulator)
```powershell
python run_app.py
```
Then open **http://127.0.0.1:8000** in your browser.

### 3. Connect Physical Hardware GPS (Optional alongside simulator)
Exclude the hardware-equipped bus (`BUS-101A`) from the simulator so your ESP32 or USB GPS drives it exclusively:
```powershell
python run_app.py --exclude-bus BUS-101A
```
- **ESP32**: Configure `hardware/esp32_gps_tracker/config.h` and flash `esp32_gps_tracker.ino`.
- **USB-TTL / Arduino + NEO-6M**:
  ```powershell
  python -m hardware.serial_gps_bridge --port COM4 --bus-id BUS-101A
  ```

### 4. Run Automated Tests
```powershell
pytest -v
```
