#ifndef SMART_BUS_CONFIG_H
#define SMART_BUS_CONFIG_H

// --- Wi-Fi Credentials (or hotspot on bus / mobile router) ---
#define WIFI_SSID       "Adventure"
#define WIFI_PASSWORD   "12345678"

// --- Backend Telemetry Endpoint ---
// Render Cloud HTTPS Endpoint (public 24/7 server)
#define SERVER_URL      "https://smartbus-ai-35mm.onrender.com/api/v1/telemetry/gps"
#define DEVICE_API_KEY  "smartbus-dev-key-2026"

// --- Bus & Hardware Identity ---
#define BUS_ID          "BUS-101A"
#define DEVICE_ID       "HW-ESP32-01"

// --- Hardware Pin Mapping (ESP32 DevKit v1 + NEO-6M) ---
#define GPS_RX_PIN      16      // Connect to NEO-6M TX
#define GPS_TX_PIN      17      // Connect to NEO-6M RX
#define GPS_BAUD        9600

#define DELAY_BTN_PIN   13      // Momentary push-button between GPIO 13 and GND
#define STATUS_LED_PIN  2       // Onboard ESP32 blue LED (solid = GPS fix + WiFi OK)

// --- Telemetry Cadence ---
#define SEND_INTERVAL_MS    2500
#define OFFLINE_BUFFER_SIZE 20

#endif // SMART_BUS_CONFIG_H
