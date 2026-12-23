# SmartBus AI — Mobile App & Google Play Store Packaging Guide

SmartBus AI is now configured as an installable **Progressive Web App (PWA)** (`manifest.webmanifest`, `sw.js`, `icon-192.png`, `icon-512.png`) and includes a **Windows Desktop App Launcher** (`SmartBus_App.bat` / `launch_desktop_app.py`).

---

## 1. Install on Your Android Phone Right Now (Local Wi-Fi PWA)
While your PC runs `python run_app.py --exclude-bus BUS-101A` on the same Wi-Fi (`Adventure`):
1. Open **Google Chrome** on your Android phone and go to `http://10.129.41.221:8000` (check your PC's current IPv4 via `ipconfig`).
2. Tap Chrome's **⋮ menu → Add to Home screen / Install app** (or tap the **Install App** button in the top bar once served over HTTPS/localhost).
3. It creates a full-screen **SmartBus AI** icon on your phone's home screen.

---

## 2. Requirements & Steps to Publish on Google Play Store

Publishing an app on the Google Play Store **cannot be done automatically from local `127.0.0.1` / LAN IPs** — it requires:

1. **Public HTTPS Deployment of the Backend:**
   - Host this FastAPI + ST-GNN backend on a cloud server with a public **HTTPS** domain (e.g., Render, Railway, AWS EC2, Azure App Service, or GCP Cloud Run) so passengers outside your home Wi-Fi can access live ETAs and WebSockets (`wss://`).
   - Update `SERVER_URL` in `hardware/esp32_gps_tracker/config.h` (or `esp8266_gps_tracker/config.h`) to point to your public server URL so the bus hardware sends live GPS there.

2. **Package the PWA into a Signed Android App Bundle (`.aab`):**
   - **Option A — PWABuilder (easiest, no local Android SDK required):**
     1. Go to https://www.pwabuilder.com and enter your public `https://...` app URL.
     2. Click **Package for Stores → Android → Generate Package**.
     3. Download the `.zip` containing your signed `.aab` (`app-release-bundle.aab`), signing keystore, and `assetlinks.json`.
   - **Option B — Bubblewrap CLI (Trusted Web Activity / TWA):**
     1. Install Node.js 18+ and Android Studio / Android SDK + JDK 17.
     2. Update `host` and `iconUrl` in `mobile/twa-manifest.json` to your public HTTPS domain.
     3. Run:
        ```bash
        npm i -g @bubblewrap/cli
        bubblewrap init --manifest https://YOUR-DOMAIN/manifest.webmanifest
        bubblewrap build
        ```
     4. Host the generated `.well-known/assetlinks.json` on your domain so Android opens the app without the Chrome URL bar.

3. **Upload & Submit in Google Play Console:**
   - Register a **Google Play Developer Account** (`https://play.google.com/console`, \$25 one-time fee + ID verification).
   - Create a new app, upload `app-release-bundle.aab`, add store screenshots, app icon (`512x512` from `frontend/icon-512.png`), a Privacy Policy URL, and submit for Google Play review.
