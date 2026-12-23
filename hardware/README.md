# Hardware GPS Tracking Implementation Guide

This directory provides the **hardware telemetry layer** for live bus tracking using real GPS receiver modules. You can deploy the onboard microcontroller unit (**ESP32 + NEO-6M GPS**) or test immediately via a **USB-to-TTL Serial GPS Bridge** connected to your PC.

---

## 1. Bill of Materials (Per Bus Unit)

| Component | Purpose | Approx. Spec |
|---|---|---|
| **ESP32 DevKit v1** (or NodeMCU-32S) | Microcontroller + Wi-Fi telemetry | 3.3V logic, Dual-core, HardwareSerial2 |
| **u-blox NEO-6M / NEO-7M GPS Module** | Live satellite positioning (NMEA 0183) | 9600 baud UART, ceramic patch antenna |
| **Momentary Push Button** (Optional) | Driver hardware delay alert switch | Connected between `GPIO 13` and `GND` |
| **5V Buck Converter / USB Power Bank** | Vehicle 12V-to-5V power supply | Micro-USB or VIN (5V) |
| **SIM800L GSM/GPRS Module** *(Optional)* | Cellular telemetry when Wi-Fi hotspot isn't used | 3.7V–4.2V LiPo / 2A supply |

---

## 2. Wiring Diagrams

### Option A: ESP32 DevKit v1 ↔ NEO-6M GPS

```text
  NEO-6M GPS Module               ESP32 DevKit v1
  +---------------+               +---------------+
  | VCC           | ------------> | 3.3V (or VIN) |
  | GND           | ------------> | GND           |
  | TX            | ------------> | GPIO 16 (RX2) |
  | RX            | <------------ | GPIO 17 (TX2) |
  +---------------+               +---------------+

  Optional Driver Delay Push Button:
  [Push Button] ---> GPIO 13 & GND (internal pull-up enabled in firmware)
```

### Option B: ESP8266MOD (NodeMCU / ESP-12E / Wemos D1 Mini) ↔ NEO-6M GPS

```text
  NEO-6M GPS Module               ESP8266MOD / NodeMCU
  +---------------+               +----------------------+
  | VCC           | ------------> | 3V3 (or VU/VIN 5V*)  |
  | GND           | ------------> | GND                  |
  | TX            | ------------> | D5 / GPIO 14 (RX)    |
  | RX            | <------------ | D6 / GPIO 12 (TX)    |
  +---------------+               +----------------------+

  Optional Driver Delay Push Button:
  [Push Button] ---> D7 / GPIO 13 & GND
```

> **Important ESP8266MOD Notes:**
> - **2.4 GHz Wi-Fi only:** ESP8266MOD does not support 5 GHz hotspots.
> - **Avoid boot pins:** `D5 (GPIO14)` and `D6 (GPIO12)` are chosen specifically so the GPS module does not interfere with flashing or boot (`GPIO0`, `GPIO2`, `GPIO15`).
> - **Power:** Many NEO-6M breakout boards include an onboard 3.3V regulator and work reliably on `VIN`/`5V` (while UART TX/RX remain 3.3V safe for ESP8266MOD).
> - **Firmware folder:** Use `hardware/esp8266_gps_tracker/esp8266_gps_tracker.ino` (Arduino IDE board: **NodeMCU 1.0 (ESP-12E Module)**) or `platformio.ini` (`nodemcuv2`).

> **Note:** NEO-6M TX/RX operate at **3.3V UART logic**, which connects directly to ESP32 `GPIO 16` / `GPIO 17` without a level shifter. Place the GPS ceramic antenna facing the sky (near the bus windshield/roof) for a valid 3D satellite fix (`fix_valid: true`).

---

## 3. Flashing the ESP32 Firmware

1. Open `hardware/esp32_gps_tracker/config.h` and set:
   - `WIFI_SSID` / `WIFI_PASSWORD` (e.g., bus mobile hotspot or depot Wi-Fi)
   - `SERVER_URL` to your backend machine's LAN IP: `http://<YOUR_PC_IP>:8000/api/v1/telemetry/gps`
   - `BUS_ID` (default `"BUS-101A"`) and `DEVICE_ID` (`"HW-ESP32-01"`)
2. **Option A — Arduino IDE:**
   - Install **ESP32 Board Package** via Boards Manager.
   - Install **TinyGPSPlus** by Mikal Hart via Library Manager.
   - Open `hardware/esp32_gps_tracker/esp32_gps_tracker.ino`, select `ESP32 Dev Module`, and click **Upload**.
3. **Option B — PlatformIO:**
   - Run inside `hardware/esp32_gps_tracker/`:
     ```bash
     pio run --target upload
     ```
4. Open Serial Monitor at **115200 baud** to observe live GPS fix status (`lat`, `lon`, `speed_kmh`, `satellites`) and HTTP `200` confirmations. If Wi-Fi drops temporarily, fixes are queued in the 20-slot offline ring buffer and flushed automatically when reconnected.

---

## 4. Direct USB-to-TTL / Arduino Bridge (`serial_gps_bridge.py`)

If you connect a **NEO-6M module** directly to your PC via a **CP2102 / FT232 USB-to-TTL adapter** (or Arduino Uno running a simple serial passthrough):

1. Wire `NEO-6M TX -> USB-TTL RX`, `VCC -> 3.3V/5V`, `GND -> GND`.
2. Check your COM port in Device Manager (e.g., `COM4`).
3. Run the bridge while the backend is running (excluding `BUS-101A` from the simulator):
   ```powershell
   python -m hardware.serial_gps_bridge --port COM4 --bus-id BUS-101A
   ```
   The frontend map immediately displays `BUS-101A` with a **LIVE HARDWARE** badge!

---

## 5. Telemetry JSON Contract (`POST /api/v1/telemetry/gps`)

```json
{
  "bus_id": "BUS-101A",
  "device_id": "HW-ESP32-01",
  "lat": 11.022510,
  "lon": 76.963512,
  "speed_kmh": 24.8,
  "heading_deg": 52.0,
  "satellites": 9,
  "hdop": 1.05,
  "fix_valid": true,
  "source": "esp32_hardware",
  "operator_button_delay": false
}
```
