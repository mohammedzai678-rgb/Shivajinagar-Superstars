"""Self-healing dual-stack (IPv4 + IPv6) Uvicorn launcher for HW-2 Mission Control API.

Binds an AF_INET6 socket with IPV6_V6ONLY=0 on ("::", 8000) so Windows browsers
resolving ``localhost`` to ``[::1]``, Vite proxies hitting ``127.0.0.1``, and
ESP32 wearables on the IPv4 LAN all connect immediately. Supervises the worker
process and restarts automatically within 0.5s if it ever exits unexpectedly.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import uvicorn

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
os.chdir(ROOT_DIR)


def run_worker() -> None:
    port = int(os.environ.get("HW2_PORT", "8000"))
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind(("::", port))
    sock.listen(2048)

    config = uvicorn.Config(
        "backend.app.main:app",
        host="::",
        port=port,
        log_level="info",
    )
    server = uvicorn.Server(config)
    server.run(sockets=[sock])


def run_supervisor() -> None:
    while True:
        rc = subprocess.call([sys.executable, str(Path(__file__).resolve()), "--worker"])
        if rc == 0:
            break
        print(f"[SUPERVISOR] Backend worker exited (rc={rc}); restarting in 0.5s...", flush=True)
        time.sleep(0.5)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        run_worker()
    else:
        run_supervisor()
