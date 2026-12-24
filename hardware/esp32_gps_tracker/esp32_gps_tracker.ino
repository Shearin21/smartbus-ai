/*
 * Smart Bus Live GPS Tracker Firmware (ESP32 + NEO-6M GPS Module)
 *
 * Features:
 *  - Parses live NMEA GPS sentences (lat, lon, speed km/h, heading, satellites, HDOP)
 *    via TinyGPS++ on HardwareSerial2.
 *  - Posts JSON telemetry every 2.5 seconds to the FastAPI backend.
 *  - Buffers GPS packets in an offline ring buffer when Wi-Fi/cellular drops and
 *    flushes automatically on reconnect.
 *  - Supports a physical driver delay button (GPIO 13 -> GND) to flag unexpected delays.
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <TinyGPS++.h>
#include "config.h"

TinyGPSPlus gps;
HardwareSerial gpsSerial(2);

struct TelemetrySample {
  double lat;
  double lon;
  float speedKmh;
  float headingDeg;
  int satellites;
  float hdop;
  bool fixValid;
  bool operatorButtonDelay;
  char timestampIso[28];
};

TelemetrySample offlineBuffer[OFFLINE_BUFFER_SIZE];
int bufferHead = 0;
int bufferCount = 0;

unsigned long lastSendMs = 0;
bool driverDelayLatched = false;
unsigned long lastBtnDebounceMs = 0;

void enqueueSample(const TelemetrySample &sample) {
  int idx = (bufferHead + bufferCount) % OFFLINE_BUFFER_SIZE;
  if (bufferCount == OFFLINE_BUFFER_SIZE) {
    bufferHead = (bufferHead + 1) % OFFLINE_BUFFER_SIZE;
  } else {
    bufferCount++;
  }
  offlineBuffer[idx] = sample;
}

bool dequeueSample(TelemetrySample &out) {
  if (bufferCount == 0) return false;
  out = offlineBuffer[bufferHead];
  bufferHead = (bufferHead + 1) % OFFLINE_BUFFER_SIZE;
  bufferCount--;
  return true;
}

void formatIsoTimestamp(char *buf, size_t len) {
  if (gps.date.isValid() && gps.time.isValid()) {
    snprintf(
        buf, len, "%04d-%02d-%02dT%02d:%02d:%02dZ",
        gps.date.year(), gps.date.month(), gps.date.day(),
        gps.time.hour(), gps.time.minute(), gps.time.second());
  } else {
    buf[0] = '\0';
  }
}

bool postTelemetryJson(const TelemetrySample &s) {
  if (WiFi.status() != WL_CONNECTED) return false;

  HTTPClient http;
  WiFiClientSecure secureClient;
  const bool useHttps = String(SERVER_URL).startsWith("https://");
  if (useHttps) {
    secureClient.setInsecure();  // Skip root CA check for Render HTTPS demo
    http.begin(secureClient, SERVER_URL);
    http.setTimeout(8000);
  } else {
    http.begin(SERVER_URL);
    http.setTimeout(3500);
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_API_KEY);

  char jsonBody[384];
  if (s.timestampIso[0] != '\0') {
    snprintf(
        jsonBody, sizeof(jsonBody),
        "{\"bus_id\":\"%s\",\"device_id\":\"%s\",\"lat\":%.6f,\"lon\":%.6f,"
        "\"speed_kmh\":%.2f,\"heading_deg\":%.1f,\"satellites\":%d,\"hdop\":%.2f,"
        "\"fix_valid\":%s,\"source\":\"esp32_hardware\",\"timestamp\":\"%s\","
        "\"operator_button_delay\":%s}",
        BUS_ID, DEVICE_ID, s.lat, s.lon, s.speedKmh, s.headingDeg, s.satellites,
        s.hdop, s.fixValid ? "true" : "false", s.timestampIso,
        s.operatorButtonDelay ? "true" : "false");
  } else {
    snprintf(
        jsonBody, sizeof(jsonBody),
        "{\"bus_id\":\"%s\",\"device_id\":\"%s\",\"lat\":%.6f,\"lon\":%.6f,"
        "\"speed_kmh\":%.2f,\"heading_deg\":%.1f,\"satellites\":%d,\"hdop\":%.2f,"
        "\"fix_valid\":%s,\"source\":\"esp32_hardware\","
        "\"operator_button_delay\":%s}",
        BUS_ID, DEVICE_ID, s.lat, s.lon, s.speedKmh, s.headingDeg, s.satellites,
        s.hdop, s.fixValid ? "true" : "false",
        s.operatorButtonDelay ? "true" : "false");
  }

  int httpCode = http.POST(jsonBody);
  http.end();
  if (httpCode >= 200 && httpCode < 300) {
    return true;
  }
  Serial.printf("[HTTP] POST failed, code=%d\n", httpCode);
  return false;
}

void ensureWifiConnected() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("[WiFi] Connecting to %s...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long startAttempt = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startAttempt < 8000) {
    delay(250);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[WiFi] Connected, IP=");
    Serial.println(WiFi.localIP());
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(STATUS_LED_PIN, OUTPUT);
  pinMode(DELAY_BTN_PIN, INPUT_PULLUP);
  digitalWrite(STATUS_LED_PIN, LOW);

  gpsSerial.begin(GPS_BAUD, SERIAL_8N1, GPS_RX_PIN, GPS_TX_PIN);
  Serial.println("\n=== Smart Bus ESP32 + NEO-6M GPS Tracker Starting ===");
  ensureWifiConnected();
}

void loop() {
  // Continuously feed NMEA characters from NEO-6M into TinyGPS++
  while (gpsSerial.available() > 0) {
    gps.encode(gpsSerial.read());
  }

  // Poll driver hardware delay alert button (active LOW)
  if (digitalRead(DELAY_BTN_PIN) == LOW && (millis() - lastBtnDebounceMs) > 600) {
    lastBtnDebounceMs = millis();
    driverDelayLatched = !driverDelayLatched;
    Serial.printf("[HARDWARE] Driver delay button toggled: %s\n",
                  driverDelayLatched ? "ACTIVE" : "CLEARED");
  }

  unsigned long now = millis();
  if (now - lastSendMs >= SEND_INTERVAL_MS) {
    lastSendMs = now;
    ensureWifiConnected();

    TelemetrySample sample;
    sample.fixValid = gps.location.isValid() && gps.location.age() < 5000;
    sample.lat = sample.fixValid ? gps.location.lat() : 0.0;
    sample.lon = sample.fixValid ? gps.location.lng() : 0.0;
    sample.speedKmh = gps.speed.isValid() ? gps.speed.kmph() : 0.0f;
    sample.headingDeg = gps.course.isValid() ? gps.course.deg() : 0.0f;
    sample.satellites = gps.satellites.isValid() ? (int)gps.satellites.value() : 0;
    sample.hdop = gps.hdop.isValid() ? (float)gps.hdop.hdop() : 99.9f;
    sample.operatorButtonDelay = driverDelayLatched;
    formatIsoTimestamp(sample.timestampIso, sizeof(sample.timestampIso));

    digitalWrite(STATUS_LED_PIN, (sample.fixValid && WiFi.status() == WL_CONNECTED) ? HIGH : LOW);

    Serial.printf("[GPS] valid=%d lat=%.6f lon=%.6f spd=%.1f km/h sats=%d chars=%lu\n",
                  sample.fixValid, sample.lat, sample.lon, sample.speedKmh, sample.satellites,
                  (unsigned long)gps.charsProcessed());

    // Flush buffered samples first if Wi-Fi recovered
    TelemetrySample buffered;
    while (bufferCount > 0 && WiFi.status() == WL_CONNECTED) {
      if (postTelemetryJson(offlineBuffer[bufferHead])) {
        dequeueSample(buffered);
      } else {
        break;
      }
    }

    if (!postTelemetryJson(sample)) {
      if (sample.fixValid) {
        enqueueSample(sample);
        Serial.printf("[Buffer] Stored offline fix (queued=%d)\n", bufferCount);
      }
    } else if (driverDelayLatched) {
      // Reset one-shot latch after successful delivery
      driverDelayLatched = false;
    }
  }
}
