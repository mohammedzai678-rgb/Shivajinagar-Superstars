"""Protocol-faithful HW-2 ESP32 Wearable Simulator (HTTP & MQTT transports).

IMPORTANT ENGINEERING RULE:
Every packet emitted by this simulator sets ``"source": "simulator"`` so the
backend, Mission Control dashboard, mobile app, and baseline learner always
distinguish synthetic scenarios from real human sensor measurements.

Supported scenarios:
  rest               Quiet seated rest (HR ~64, SpO2 ~97.6, Skin Temp ~33.5 C)
  exercise           Moderate exercise ramp (activity MODERATE, HR ~128 bpm)
  hr_drift_amber     Sustained resting HR elevation (+4.2 SD) triggering AMBER alert
  spo2_drop          Rapid desaturation (<88%) triggering safety-net RED alert
  poor_contact       Optical probe lifted -> NO_CONTACT / UNRELIABLE -> monitoring_degraded
  motion_artefact    High wrist motion -> MOTION / UNRELIABLE (no false HR alarm)
  fall               3.6g impact spike followed by >20 s stillness + fall_suspected alert
  sos                Monitoring + immediate watch button SOS event with outbox retry/ACK
  offline_then_sync  Buffers 15 s of readings + SOS while offline, then drains outbox SOS-first
"""
from __future__ import annotations

import argparse
import json
import math
import random
import secrets
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import paho.mqtt.client as mqtt

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.alerts.engine import AlertEngine, MetricSample

SCENARIOS = (
    "rest",
    "exercise",
    "hr_drift_amber",
    "spo2_drop",
    "poor_contact",
    "motion_artefact",
    "fall",
    "sos",
    "offline_then_sync",
)


def iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def compact_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class WearableSimulator:
    def __init__(
        self,
        device_id: str,
        device_token: str,
        transport: str = "http",
        api_base: str = "http://localhost:8000",
        mqtt_host: str = "localhost",
        mqtt_port: int = 1883,
        astronaut_id: str | None = "AST-001",
    ) -> None:
        self.device_id = device_id.upper()
        self.device_token = device_token
        self.transport = transport
        self.api_base = api_base.rstrip("/")
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.astronaut_id = astronaut_id

        self.boot_id = secrets.token_hex(4)
        self.seq = 0
        self.start_mono = time.monotonic()
        self.session_id = f"SES-{self.device_id}-{compact_utc()}"
        self.outbox: deque[tuple[str, dict[str, Any]]] = deque()
        self.acked_ids: set[str] = set()

        # Default personal baseline used if server has none yet sohr_drift_amber works standalone
        default_baseline = {
            "version": 1,
            "metrics": {
                "hr": {
                    "rest": {"center": 64.0, "scale": 4.0, "n": 240},
                    "light": {"center": 84.0, "scale": 7.0, "n": 120},
                    "active": {"center": 128.0, "scale": 12.0, "n": 120},
                },
                "spo2": {"rest": {"center": 97.5, "scale": 0.9, "n": 240}},
                "temp": {"rest": {"center": 33.5, "scale": 0.35, "n": 240}},
            },
        }
        self.engine = AlertEngine(device_id=self.device_id, monitoring=True, baseline=default_baseline)
        self._http = httpx.Client(timeout=10.0)
        self._mqtt: mqtt.Client | None = None

        if self.transport == "mqtt":
            self._setup_mqtt()

    def _setup_mqtt(self) -> None:
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.device_id,
            protocol=mqtt.MQTTv311,
        )
        client.username_pw_set(self.device_id, self.device_token)
        client.on_connect = self._on_mqtt_connect
        client.on_message = self._on_mqtt_message
        client.connect(self.mqtt_host, self.mqtt_port, keepalive=30)
        client.loop_start()
        self._mqtt = client

    def _on_mqtt_connect(self, client: mqtt.Client, _ud: Any, _fl: Any, rc: Any, _pr: Any = None) -> None:
        if getattr(rc, "value", rc) == 0:
            client.subscribe(f"hw2/v1/devices/{self.device_id}/down/#", qos=1)

    def _on_mqtt_message(self, _client: mqtt.Client, _ud: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            env = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return
        if env.get("type") == "ack":
            p = env.get("payload") or {}
            self._apply_ack(p.get("msg_ids", []), p.get("event_ids", []), p.get("duplicates", []))
        elif env.get("type") == "baseline" and env.get("payload"):
            self.engine.update_baseline(env["payload"])
        elif env.get("type") == "config" and env.get("payload"):
            self.astronaut_id = env["payload"].get("astronaut_id") or self.astronaut_id

    def _apply_ack(self, msg_ids: list[str], event_ids: list[str], duplicates: list[str]) -> None:
        confirmed = set(msg_ids) | set(event_ids) | set(duplicates)
        self.acked_ids.update(confirmed)
        if not self.outbox:
            return
        remaining: deque[tuple[str, dict[str, Any]]] = deque()
        for topic_suffix, env in self.outbox:
            ev_id = (env.get("payload") or {}).get("event_id")
            if env["msg_id"] in self.acked_ids or (ev_id and ev_id in self.acked_ids):
                continue
            remaining.append((topic_suffix, env))
        self.outbox = remaining

    def _make_envelope(self, msg_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.seq += 1
        ts_ms = int((time.monotonic() - self.start_mono) * 1000)
        return {
            "v": 1,
            "type": msg_type,
            "msg_id": f"{self.device_id}:{self.boot_id}:{self.seq}",
            "seq": self.seq,
            "device_id": self.device_id,
            "astronaut_id": self.astronaut_id,
            "ts_utc": iso_now(),
            "ts_ms": ts_ms,
            "time_src": "ntp",
            "source": "simulator",
            "payload": payload,
        }

    def enqueue_reliable(self, topic_suffix: str, env: dict[str, Any], sos_priority: bool = False) -> None:
        if sos_priority:
            self.outbox.appendleft((topic_suffix, env))
        else:
            self.outbox.append((topic_suffix, env))

    def transmit(self, envelopes: list[tuple[str, dict[str, Any]]], offline: bool = False) -> None:
        if offline or not envelopes:
            return
        if self.transport == "http":
            headers = {"Authorization": f"Device {self.device_id}:{self.device_token}"}
            body = {"messages": [env for _, env in envelopes]}
            resp = self._http.post(f"{self.api_base}/api/v1/device/telemetry", headers=headers, json=body)
            resp.raise_for_status()
            ack = resp.json()
            self._apply_ack(ack.get("msg_ids", []), ack.get("event_ids", []), ack.get("duplicates", []))
        elif self._mqtt is not None:
            for suffix, env in envelopes:
                topic = f"hw2/v1/devices/{self.device_id}/{suffix}"
                retain = suffix == "device/status"
                self._mqtt.publish(topic, json.dumps(env, separators=(",", ":")), qos=0, retain=retain)

    def sync_initial(self) -> None:
        if self.transport == "http":
            headers = {"Authorization": f"Device {self.device_id}:{self.device_token}"}
            resp = self._http.get(f"{self.api_base}/api/v1/device/sync", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                cfg = data.get("config") or {}
                self.astronaut_id = cfg.get("astronaut_id") or self.astronaut_id
                if data.get("baseline"):
                    self.engine.update_baseline(data["baseline"])

    def _synthesize_tick(self, scenario: str, t: int, rng: random.Random) -> dict[str, Any]:
        hr_v: float | None = 64.0 + 1.5 * math.sin(t / 9.0) + rng.uniform(-0.8, 0.8)
        hr_q = "GOOD"
        spo2_v: float | None = 97.6 + rng.uniform(-0.3, 0.3)
        spo2_q = "GOOD"
        temp_v: float | None = 33.5 + 0.05 * math.sin(t / 30.0) + rng.uniform(-0.04, 0.04)
        temp_q = "GOOD"
        activity = "REST"
        enmo_mg = 11.0 + rng.uniform(-2.0, 3.0)
        gyro_dps = 1.6 + rng.uniform(-0.4, 0.8)
        impact = False
        still_s = t

        if scenario == "exercise":
            activity = "MODERATE"
            enmo_mg = 215.0 + rng.uniform(-20.0, 25.0)
            gyro_dps = 48.0 + rng.uniform(-8.0, 8.0)
            hr_v = min(134.0, 74.0 + t * 1.4) + rng.uniform(-1.5, 1.5)
            temp_v = 33.8 + min(0.8, t * 0.01)
            still_s = 0
        elif scenario == "hr_drift_amber":
            # +4.25 SD above resting 64.0 (scale 4.0) -> z ~ 4.25 -> raises AMBER at 60 s
            hr_v = 81.0 + rng.uniform(-0.4, 0.4)
        elif scenario == "spo2_drop":
            spo2_v = 85.5 + rng.uniform(-0.4, 0.4)
        elif scenario == "poor_contact":
            hr_v = None
            hr_q = "NO_CONTACT"
            spo2_v = None
            spo2_q = "NO_CONTACT"
        elif scenario == "motion_artefact":
            activity = "VIGOROUS"
            enmo_mg = 380.0 + rng.uniform(-30.0, 30.0)
            gyro_dps = 95.0 + rng.uniform(-15.0, 15.0)
            hr_v = None
            hr_q = "MOTION"
            spo2_v = None
            spo2_q = "MOTION"
            still_s = 0
        elif scenario == "fall":
            if t == 2:
                impact = True
                enmo_mg = 3400.0
                gyro_dps = 240.0
                still_s = 0
            elif t > 2:
                enmo_mg = 4.0
                gyro_dps = 0.3
                still_s = t - 2

        return {
            "hr_v": round(hr_v, 1) if hr_v is not None else None,
            "hr_q": hr_q,
            "spo2_v": round(min(100.0, spo2_v), 1) if spo2_v is not None else None,
            "spo2_q": spo2_q,
            "temp_v": round(temp_v, 2) if temp_v is not None else None,
            "temp_q": temp_q,
            "activity": activity,
            "enmo_mg": round(max(0.0, enmo_mg), 1),
            "gyro_dps": round(max(0.0, gyro_dps), 1),
            "impact": impact,
            "still_s": still_s,
        }

    def run(self, scenario: str, duration_s: int, tick_sleep_s: float = 1.0, seed: int = 42) -> dict[str, Any]:
        rng = random.Random(seed)
        self.sync_initial()

        start_env = self._make_envelope(
            "session.event",
            {
                "session_id": self.session_id,
                "action": "start",
                "at": iso_now(),
                "sensors_ok": {"max30102": True, "max30205": True, "mpu6050": True},
            },
        )
        self.enqueue_reliable("device/session", start_env)

        status_env = self._make_envelope(
            "device.status",
            {
                "online": True,
                "fw_version": "1.0.0-sim",
                "uptime_s": 10,
                "heap_free": 184320,
                "rssi": -54,
                "transport": self.transport,
                "battery": {"pct": 91, "mv": 4060, "charging": False},
                "sensors": {
                    "max30102": "OK",
                    "max30205": "OK",
                    "mpu6050": "OK",
                    "ds3231": "OK",
                    "touch": "OK",
                    "mic": "OK",
                    "speaker": "OK",
                },
                "time_src": "ntp",
                "monitoring": True,
                "session_id": self.session_id,
                "outbox_depth": len(self.outbox),
                "baseline_version": 1,
            },
        )
        self.transmit([("device/status", status_env)] + list(self.outbox))

        history_buf: list[dict[str, Any]] = []
        alerts_emitted = 0
        sos_emitted = 0

        for t in range(duration_s):
            is_offline = scenario == "offline_then_sync" and t < max(1, (duration_s * 2) // 3)
            sim = self._synthesize_tick(scenario, t, rng)
            tick = self.engine.step(
                samples={
                    "hr": MetricSample(v=sim["hr_v"], q=sim["hr_q"]),
                    "spo2": MetricSample(v=sim["spo2_v"], q=sim["spo2_q"]),
                    "temp": MetricSample(v=sim["temp_v"], q=sim["temp_q"]),
                },
                activity=sim["activity"],
                dt=1.0,
                t=t,
            )

            live_payload = {
                "session_id": self.session_id,
                "hr": {
                    "v": sim["hr_v"],
                    "q": sim["hr_q"],
                    "state": tick.states["hr"],
                    "z": round(tick.z_scores["hr"], 2) if tick.z_scores["hr"] is not None else None,
                },
                "spo2": {
                    "v": sim["spo2_v"],
                    "q": sim["spo2_q"],
                    "state": tick.states["spo2"],
                    "z": round(tick.z_scores["spo2"], 2) if tick.z_scores["spo2"] is not None else None,
                    "calibrated": False,
                },
                "temp": {
                    "v": sim["temp_v"],
                    "q": sim["temp_q"],
                    "state": tick.states["temp"],
                    "z": round(tick.z_scores["temp"], 2) if tick.z_scores["temp"] is not None else None,
                    "site": "skin",
                },
                "motion": {
                    "activity": sim["activity"],
                    "enmo_mg": sim["enmo_mg"],
                    "gyro_dps": sim["gyro_dps"],
                    "pitch": 2.4,
                    "roll": -1.1,
                    "impact": sim["impact"],
                    "still_s": sim["still_s"],
                },
                "ppg": {"pi": 1.4 if sim["hr_q"] == "GOOD" else 0.05, "ir_dc": 118000, "red_dc": 94000},
                "overall": tick.overall,
                "battery": {"pct": 91, "mv": 4060, "charging": False},
                "rssi": -55,
                "acq_lat_ms": 8,
            }
            live_env = self._make_envelope("vitals.live", live_payload)
            batch_to_send: list[tuple[str, dict[str, Any]]] = []

            if is_offline:
                history_buf.append(
                    {
                        "ts_utc": live_env["ts_utc"],
                        "hr": sim["hr_v"],
                        "hr_q": sim["hr_q"],
                        "spo2": sim["spo2_v"],
                        "spo2_q": sim["spo2_q"],
                        "temp": sim["temp_v"],
                        "temp_q": sim["temp_q"],
                        "activity": sim["activity"],
                        "enmo_mg": sim["enmo_mg"],
                        "overall": tick.overall,
                    }
                )
            else:
                if history_buf:
                    hist_env = self._make_envelope(
                        "vitals.history",
                        {"session_id": self.session_id, "records": list(history_buf)},
                    )
                    self.enqueue_reliable("vitals/history", hist_env)
                    history_buf.clear()
                batch_to_send.append(("vitals/live", live_env))

            # Queue any alert transitions
            for ev in tick.events:
                topic_sub = "alerts/warning" if ev.level == "RED" else "alerts/caution"
                al_env = self._make_envelope(
                    "alert.event",
                    {
                        "alert_id": ev.alert_id,
                        "kind": ev.kind,
                        "metric": ev.metric,
                        "level": ev.level,
                        "previous_level": ev.previous_level,
                        "value": ev.value,
                        "z": round(ev.z, 2) if ev.z is not None else None,
                        "baseline": ev.baseline,
                        "activity": ev.activity,
                        "quality": ev.quality,
                        "rule": ev.rule,
                        "reason": ev.reason,
                        "started_at": live_env["ts_utc"],
                        "session_id": self.session_id,
                    },
                )
                self.enqueue_reliable(topic_sub, al_env)
                alerts_emitted += 1

            # Fall suspected state machine check (impact at t=2 + >=20s stillness)
            if scenario == "fall" and t == 23:
                fall_env = self._make_envelope(
                    "alert.event",
                    {
                        "alert_id": f"ALR-{self.device_id}-{compact_utc()}-motion-{secrets.token_hex(2)}",
                        "kind": "raised",
                        "metric": "motion",
                        "level": "RED",
                        "previous_level": "GREEN",
                        "value": 3400.0,
                        "z": None,
                        "activity": "REST",
                        "quality": "GOOD",
                        "rule": "fall_suspected",
                        "reason": "3.4g impact followed by >20 s stillness with no prompt dismissal",
                        "started_at": live_env["ts_utc"],
                        "session_id": self.session_id,
                    },
                )
                self.enqueue_reliable("alerts/warning", fall_env)
                alerts_emitted += 1

            # Trigger SOS in 'sos' or 'offline_then_sync' scenario
            if (scenario == "sos" and t == 1) or (scenario == "offline_then_sync" and t == 2):
                sos_id = f"SOS-{self.device_id}-{compact_utc()}-{secrets.token_hex(2)}"
                sos_env = self._make_envelope(
                    "sos.event",
                    {
                        "event_id": sos_id,
                        "status": "active",
                        "trigger": "button",
                        "triggered_at": live_env["ts_utc"],
                        "attempt": 1,
                        "latest_vitals": {
                            "hr": {"v": sim["hr_v"], "q": sim["hr_q"]},
                            "spo2": {"v": sim["spo2_v"], "q": sim["spo2_q"]},
                            "temp": {"v": sim["temp_v"], "q": sim["temp_q"]},
                            "captured_at": live_env["ts_utc"],
                        },
                        "motion": {
                            "activity": sim["activity"],
                            "impact": sim["impact"],
                            "still_s": sim["still_s"],
                        },
                        "battery": {"pct": 91},
                        "session_id": self.session_id,
                    },
                )
                # SOS prioritized at head of outbox per PROTOCOL.md §7.4
                self.enqueue_reliable("emergency/sos", sos_env, sos_priority=True)
                sos_emitted += 1

            if not is_offline:
                # Drain outbox SOS-first alongside live telemetry
                to_tx = list(self.outbox) + batch_to_send
                self.transmit(to_tx, offline=False)

            if tick_sleep_s > 0 and t + 1 < duration_s:
                time.sleep(tick_sleep_s)

        stop_env = self._make_envelope(
            "session.event",
            {"session_id": self.session_id, "action": "stop", "at": iso_now(), "samples": duration_s},
        )
        self.enqueue_reliable("device/session", stop_env)
        self.transmit(list(self.outbox), offline=False)

        return {
            "device_id": self.device_id,
            "session_id": self.session_id,
            "scenario": scenario,
            "ticks": duration_s,
            "alerts_emitted": alerts_emitted,
            "sos_emitted": sos_emitted,
            "remaining_outbox": len(self.outbox),
        }

    def close(self) -> None:
        self._http.close()
        if self._mqtt is not None:
            self._mqtt.loop_stop()
            self._mqtt.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the HW-2 protocol-faithful wearable simulator (SIMULATED tag).")
    parser.add_argument("--device-id", required=True, help="Registered device ID (e.g., HW2-24A16012AB3C)")
    parser.add_argument("--token", required=True, help="Device authentication token")
    parser.add_argument("--transport", choices=("http", "mqtt"), default="http")
    parser.add_argument("--api-base", default="http://localhost:8000")
    parser.add_argument("--mqtt-host", default="localhost")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--scenario", choices=SCENARIOS, default="rest")
    parser.add_argument("--duration", type=int, default=15, help="Simulation duration in 1-Hz ticks")
    parser.add_argument("--interval", type=float, default=1.0, help="Wall-clock seconds per tick (0 for fast replay)")
    args = parser.parse_args()

    sim = WearableSimulator(
        device_id=args.device_id,
        device_token=args.token,
        transport=args.transport,
        api_base=args.api_base,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
    )
    try:
        summary = sim.run(scenario=args.scenario, duration_s=args.duration, tick_sleep_s=args.interval)
        print(json.dumps(summary, indent=2))
    finally:
        sim.close()


if __name__ == "__main__":
    main()
