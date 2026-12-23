"""Desktop App Launcher for SmartBus AI.

Starts the SmartBus backend (if not already running on port 8000) and opens the
UI in a standalone native-style application window (no browser tabs/address bar)
via Microsoft Edge or Google Chrome `--app=` mode.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
APP_URL = "http://127.0.0.1:8000"
HEALTH_URL = f"{APP_URL}/api/v1/health"


def is_server_running() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def find_app_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return shutil.which("msedge") or shutil.which("chrome")


def main() -> None:
    server_proc = None
    if not is_server_running():
        print("[SmartBus App] Starting backend server...")
        server_proc = subprocess.Popen(
            [sys.executable, str(ROOT_DIR / "run_app.py"), "--exclude-bus", "BUS-101A"],
            cwd=str(ROOT_DIR),
        )
        for _ in range(30):
            if is_server_running():
                break
            time.sleep(0.5)

    browser = find_app_browser()
    if browser:
        print(f"[SmartBus App] Launching standalone app window via {browser}")
        subprocess.Popen([browser, f"--app={APP_URL}", "--window-size=1360,860"])
    else:
        webbrowser.open(APP_URL)

    if server_proc is not None:
        try:
            server_proc.wait()
        except KeyboardInterrupt:
            server_proc.terminate()


if __name__ == "__main__":
    main()
