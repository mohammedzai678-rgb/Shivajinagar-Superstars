"""Wireless Bluetooth Low Energy (BLE GATT) Base-Station Gateway for HW-2.

Discovers the ESP32 wearable ("HW2-8C94DF4CD9C8" / Nordic UART GATT service)
over the base computer's Bluetooth LE radio, streams 1-Hz live vitals, outbox
history, alerts, SOS, reminders, and assistant queries into the Mission Control
API (http://127.0.0.1:8000), and pushes ACKs, UTC time, baseline updates,
reminders, and admin uploaded crew messages wirelessly back to the watch.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import httpx
from bleak import BleakClient, BleakScanner

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
os.chdir(ROOT_DIR)

from backend.app.database.session import get_session_factory, init_db
from backend.app.models.entities import Device
from backend.app.services.auth import generate_device_token, sha256_hex

logging.basicConfig(level=logging.INFO, format="%(asctime)s [BLE-GATEWAY] %(message)s")
logger = logging.getLogger("hw2.ble_gateway")

BLE_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
BLE_RX_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
BLE_TX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"


def ensure_device_token(device_id: str) -> str:
    """Return a valid raw device token matching ``device_id`` in SQLite."""
    init_db()
    tok_file = ROOT_DIR / "data" / f".device_token_{device_id}"
    sf = get_session_factory()
    with sf() as db:
        dev = db.get(Device, device_id)
        if dev is None:
            raw_tok, tok_hash = generate_device_token()
            dev = Device(
                device_id=device_id,
                label="ESP32 Wearable (Wi-Fi + BLE)",
                token_hash=tok_hash,
                astronaut_id="AST-001",
                online=True,
            )
            db.add(dev)
            db.commit()
            tok_file.write_text(raw_tok, encoding="utf-8")
            return raw_tok

        if tok_file.exists():
            saved = tok_file.read_text(encoding="utf-8").strip()
            if saved and sha256_hex(saved) == dev.token_hash:
                return saved

        raw_tok, tok_hash = generate_device_token()
        dev.token_hash = tok_hash
        db.commit()
        tok_file.write_text(raw_tok, encoding="utf-8")
        return raw_tok


def _hash_json(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def write_downlink(client: BleakClient, lock: asyncio.Lock, suffix: str, payload_obj: dict[str, Any]) -> None:
    if not client.is_connected:
        return
    compact = json.dumps({"payload": payload_obj}, separators=(",", ":"), ensure_ascii=False)
    data = f"{suffix} {compact}\n".encode("utf-8")
    chunk_size = 180
    async with lock:
        for idx in range(0, len(data), chunk_size):
            if not client.is_connected:
                break
            await client.write_gatt_char(BLE_RX_CHAR_UUID, data[idx : idx + chunk_size], response=False)
            if idx + chunk_size < len(data):
                await asyncio.sleep(0.012)


async def run_gateway(target_name: str = "HW2-8C94DF4CD9C8", api_base: str = "http://127.0.0.1:8000") -> None:
    raw_token = ensure_device_token(target_name)
    auth_headers = {"Authorization": f"Device {target_name}:{raw_token}"}

    async with httpx.AsyncClient(base_url=api_base, timeout=8.0) as http:
        while True:
            try:
                logger.info("Scanning over Bluetooth LE for %s ...", target_name)
                found = await BleakScanner.find_device_by_filter(
                    lambda d, ad: (d.name and d.name.startswith("HW2-"))
                    or (ad and BLE_SERVICE_UUID in [u.lower() for u in (ad.service_uuids or [])]),
                    timeout=8.0,
                )
                if found is None:
                    await asyncio.sleep(1.5)
                    continue

                dev_id = found.name if (found.name and found.name.startswith("HW2-")) else target_name
                if dev_id != target_name:
                    target_name = dev_id
                    raw_token = ensure_device_token(target_name)
                    auth_headers = {"Authorization": f"Device {target_name}:{raw_token}"}

                logger.info("Found BLE wearable %s (%s) — connecting wirelessly...", dev_id, found.address)
                disconnected_ev = asyncio.Event()
                rx_buffer = bytearray()
                inbound_lines: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
                write_lock = asyncio.Lock()

                def on_disconnect(_c: BleakClient) -> None:
                    logger.info("BLE wearable %s disconnected.", dev_id)
                    disconnected_ev.set()

                def on_tx_notify(_sender: Any, chunk: bytearray) -> None:
                    rx_buffer.extend(chunk)
                    while True:
                        nl = rx_buffer.find(b"\n")
                        if nl < 0:
                            if len(rx_buffer) > 16384:
                                rx_buffer.clear()
                            break
                        raw_line = bytes(rx_buffer[:nl])
                        del rx_buffer[: nl + 1]
                        text_line = raw_line.decode("utf-8", errors="replace").strip()
                        if text_line:
                            try:
                                inbound_lines.put_nowait(text_line)
                            except asyncio.QueueFull:
                                pass

                async with BleakClient(found, disconnected_callback=on_disconnect, timeout=15.0) as client:
                    await client.start_notify(BLE_TX_CHAR_UUID, on_tx_notify)
                    logger.info("Wireless BLE GATT link ACTIVE with %s (MTU=%s)", dev_id, getattr(client, "mtu_size", "?"))

                    cached_hashes: dict[str, str] = {}
                    seen_msg_ids: set[str] = set()
                    last_sync = 0.0
                    tx_count = 0

                    while client.is_connected and not disconnected_ev.is_set():
                        now_m = asyncio.get_running_loop().time()
                        if now_m - last_sync >= 8.0:
                            first_sync = last_sync == 0.0
                            last_sync = now_m
                            try:
                                sr = await http.get("/api/v1/device/sync", headers=auth_headers)
                                if sr.status_code == 200:
                                    sdata = sr.json()
                                    if first_sync and sdata.get("time"):
                                        await write_downlink(client, write_lock, "down/time", sdata["time"])
                                    for key, suffix in (
                                        ("config", "down/config"),
                                        ("baseline", "down/baseline"),
                                        ("reminders", "down/reminders"),
                                    ):
                                        val = sdata.get(key)
                                        if val is not None:
                                            h = _hash_json(val)
                                            if cached_hashes.get(key) != h:
                                                cached_hashes[key] = h
                                                await write_downlink(client, write_lock, suffix, val)
                                    for m in sdata.get("messages") or []:
                                        if isinstance(m, dict):
                                            mid = str(m.get("message_id") or "")
                                            if not mid or mid not in seen_msg_ids:
                                                if mid:
                                                    seen_msg_ids.add(mid)
                                                await write_downlink(client, write_lock, "down/message", m)
                                elif sr.status_code == 401:
                                    raw_token = ensure_device_token(target_name)
                                    auth_headers = {"Authorization": f"Device {target_name}:{raw_token}"}
                            except Exception as exc:
                                logger.warning("BLE sync poll warning: %s", exc)

                        try:
                            line = await asyncio.wait_for(inbound_lines.get(), timeout=0.5)
                        except asyncio.TimeoutError:
                            continue

                        try:
                            env_obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue

                        msg_type = env_obj.get("type")
                        if msg_type == "sync.request":
                            last_sync = 0.0
                            continue

                        if msg_type == "assistant.request":
                            p = env_obj.get("payload") or {}
                            try:
                                ar = await http.post(
                                    "/api/v1/device/assistant",
                                    headers=auth_headers,
                                    json={
                                        "request_id": p.get("request_id", "REQ-BLE"),
                                        "text": p.get("text", ""),
                                        "want_audio": bool(p.get("want_audio", False)),
                                    },
                                )
                                if ar.status_code == 200:
                                    await write_downlink(client, write_lock, "down/assistant", ar.json())
                            except Exception as exc:
                                logger.warning("BLE assistant forward error: %s", exc)
                            continue

                        try:
                            resp = await http.post("/api/v1/device/telemetry", headers=auth_headers, json=env_obj)
                            if resp.status_code == 200:
                                tx_count += 1
                                ack = resp.json()
                                for m in ack.get("messages") or []:
                                    if isinstance(m, dict) and m.get("message_id"):
                                        seen_msg_ids.add(str(m["message_id"]))
                                await write_downlink(client, write_lock, "down/ack", ack)
                                if tx_count == 1 or tx_count % 15 == 0:
                                    logger.info("BLE streamed %d wireless envelopes from %s -> 200 OK", tx_count, dev_id)
                            elif resp.status_code == 401:
                                raw_token = ensure_device_token(target_name)
                                auth_headers = {"Authorization": f"Device {target_name}:{raw_token}"}
                            else:
                                logger.warning("Telemetry rejected (%d): %s", resp.status_code, resp.text[:160])
                        except Exception as exc:
                            logger.warning("BLE telemetry forward error: %s", exc)

            except Exception as exc:
                logger.warning("BLE gateway cycle warning (%s); reconnecting in 2s...", exc)
                await asyncio.sleep(2.0)


if __name__ == "__main__":
    target = os.environ.get("HW2_DEVICE_ID", "HW2-8C94DF4CD9C8")
    api_url = os.environ.get("HW2_API_BASE", "http://127.0.0.1:8000")
    asyncio.run(run_gateway(target_name=target, api_base=api_url))
