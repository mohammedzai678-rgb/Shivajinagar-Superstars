"""MQTT 3.1.1 IoT Gateway sharing the unified ingestion pipeline with HTTP.

Uses ``paho-mqtt`` v2 with background auto-reconnect so the backend runs cleanly
even when Mosquitto is offline or ``MQTT_ENABLED=false``.
"""
from __future__ import annotations

import json
import logging
import ssl
import threading
from typing import Any

import paho.mqtt.client as mqtt

from backend.app.config import get_settings
from backend.app.database.session import get_session_factory
from backend.app.models.entities import Device
from backend.app.services.downlink import set_mqtt_publish_hook
from backend.app.services.ingestion import process_device_envelopes

logger = logging.getLogger("hw2.mqtt")


class MQTTGateway:
    def __init__(self) -> None:
        self._client: mqtt.Client | None = None
        self._connected = False
        self._running = False
        self._lock = threading.Lock()

    @property
    def is_connected(self) -> bool:
        return self._connected

    def health_status(self) -> str:
        settings = get_settings()
        if not settings.MQTT_ENABLED:
            return "disabled"
        return "ok" if self._connected else "unavailable"

    def start(self) -> None:
        settings = get_settings()
        set_mqtt_publish_hook(self.publish)
        if not settings.MQTT_ENABLED:
            logger.info("MQTT_ENABLED=false; MQTT gateway disabled.")
            return

        with self._lock:
            if self._running:
                return
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=settings.MQTT_CLIENT_ID,
                protocol=mqtt.MQTTv311,
            )
            if settings.MQTT_SERVICE_USERNAME:
                client.username_pw_set(
                    settings.MQTT_SERVICE_USERNAME,
                    settings.MQTT_SERVICE_PASSWORD or None,
                )
            if settings.MQTT_TLS:
                ca_certs = settings.MQTT_CA_CERT.strip() or None
                client.tls_set(ca_certs=ca_certs, tls_version=ssl.PROTOCOL_TLS_CLIENT)

            client.reconnect_delay_set(min_delay=1, max_delay=30)
            client.on_connect = self._on_connect
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message

            self._client = client
            self._running = True
            try:
                client.connect_async(settings.MQTT_HOST, settings.MQTT_PORT, keepalive=60)
                client.loop_start()
                logger.info(
                    "MQTT gateway connecting in background to %s:%s",
                    settings.MQTT_HOST,
                    settings.MQTT_PORT,
                )
            except Exception as exc:
                logger.warning("MQTT initial connect_async warning (will retry): %s", exc)

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._connected = False
            client = self._client
            self._client = None
        if client is not None:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:
                pass

    def publish(self, topic: str, envelope: dict[str, Any], retain: bool = False) -> bool:
        client = self._client
        if client is None or not self._connected:
            return False
        try:
            raw = json.dumps(envelope, separators=(",", ":"))
            info = client.publish(topic, payload=raw, qos=1, retain=retain)
            return info.rc == mqtt.MQTT_ERR_SUCCESS
        except Exception as exc:
            logger.warning("MQTT publish error on %s: %s", topic, exc)
            return False

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: Any,
        _flags: Any,
        reason_code: Any,
        _properties: Any = None,
    ) -> None:
        rc_val = getattr(reason_code, "value", reason_code)
        if rc_val == 0:
            self._connected = True
            client.subscribe("hw2/v1/devices/+/#", qos=1)
            logger.info("MQTT gateway connected and subscribed to hw2/v1/devices/+/#")
        else:
            self._connected = False
            logger.warning("MQTT broker refused connection: reason_code=%s", reason_code)

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: Any,
        _disconnect_flags: Any = None,
        reason_code: Any = None,
        _properties: Any = None,
    ) -> None:
        self._connected = False
        if self._running:
            logger.info("MQTT gateway disconnected (reason=%s); paho will auto-reconnect.", reason_code)

    def _on_message(self, _client: mqtt.Client, _userdata: Any, msg: mqtt.MQTTMessage) -> None:
        topic = msg.topic
        parts = topic.split("/")
        # Topic layout: hw2 / v1 / devices / {device_id} / <subtopic...>
        if len(parts) < 5 or parts[0] != "hw2" or parts[1] != "v1" or parts[2] != "devices":
            return
        if parts[4] == "down":
            return
        topic_device_id = parts[3]

        try:
            payload_obj = json.loads(msg.payload.decode("utf-8"))
        except Exception as exc:
            logger.warning("Invalid JSON on MQTT topic %s: %s", topic, exc)
            return

        session_factory = get_session_factory()
        db = session_factory()
        try:
            device = db.get(Device, topic_device_id)
            if device is None:
                logger.warning("MQTT message from unregistered device_id=%s ignored", topic_device_id)
                return
            # Handle retained Last Will minimal payload that may omit msg_id/ts_utc
            if isinstance(payload_obj, dict) and payload_obj.get("type") == "device.status":
                payload_obj.setdefault("msg_id", f"{topic_device_id}:lwt:0")
                payload_obj.setdefault("seq", 0)
                payload_obj.setdefault("ts_utc", "1970-01-01T00:00:00.000Z")
                payload_obj.setdefault("time_src", "rtc")
                payload_obj.setdefault("source", "device")

            envelopes = payload_obj["messages"] if "messages" in payload_obj else [payload_obj]
            process_device_envelopes(db, device, envelopes, via_mqtt=True)
        except Exception as exc:
            db.rollback()
            logger.exception("Error ingesting MQTT message on %s: %s", topic, exc)
        finally:
            db.close()


mqtt_gateway = MQTTGateway()
