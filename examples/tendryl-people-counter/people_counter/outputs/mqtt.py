"""Publish counts over MQTT as JSON (FR-23). Topic layout and schema: docs/mqtt.md.

Topics (``<prefix>`` defaults to ``tendryl/people-counter``, ``<device>`` to the hostname):

* ``<prefix>/<device>/counts``: latest counts, retained, every ``interval_s``
* ``<prefix>/<device>/status``: ``online`` / ``offline`` (retained; ``offline`` is the
  broker-side "last will", so subscribers learn when the camera drops off)

Connection is asynchronous with automatic reconnect, so a missing or restarting
broker never blocks counting.
"""

from __future__ import annotations

import json
import logging
import socket
import ssl
from datetime import UTC, datetime
from typing import Any

from people_counter.config.schema import MqttConfig

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1


def counts_payload(timestamp: float, device: str, series: dict[str, int]) -> dict[str, Any]:
    regions = {k.split(":", 1)[1]: v for k, v in series.items() if k.startswith("region:")}
    tripwires: dict[str, dict[str, int]] = {}
    for k, v in series.items():
        if k.startswith("tripwire:"):
            name, direction = k[len("tripwire:") :].rsplit(":", 1)
            tripwires.setdefault(name, {"in": 0, "out": 0})[direction] = v
    # Series from other analytics modules (see docs/adding-a-module.md).
    other = {
        k: v
        for k, v in series.items()
        if k not in ("total", "outside") and not k.startswith(("region:", "tripwire:"))
    }
    return {
        "schema": SCHEMA_VERSION,
        "device": device,
        "timestamp": datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds"),
        "total": series.get("total", 0),
        "outside": series.get("outside"),
        "regions": regions,
        "tripwires": tripwires,
        "other": other,
    }


class MqttOutput:
    def __init__(self, config: MqttConfig) -> None:
        import paho.mqtt.client as mqtt

        self.config = config
        self.device = config.device_id or socket.gethostname()
        base = f"{config.topic_prefix.rstrip('/')}/{self.device}"
        self.counts_topic = f"{base}/counts"
        self.status_topic = f"{base}/status"

        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.client_id or f"people-counter-{self.device}",
        )
        if config.username:
            self._client.username_pw_set(config.username, config.password or None)
        if config.tls.enabled:
            self._client.tls_set(
                ca_certs=config.tls.ca_file or None,
                certfile=config.tls.certfile or None,
                keyfile=config.tls.keyfile or None,
                cert_reqs=ssl.CERT_REQUIRED,
            )
            self._client.tls_insecure_set(config.tls.insecure)
        self._client.will_set(self.status_topic, "offline", qos=1, retain=True)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.connected = False

    def start(self) -> None:
        log.info("MQTT: connecting to %s:%s", self.config.host, self.config.port)
        self._client.connect_async(self.config.host, self.config.port, keepalive=30)
        self._client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            log.warning("MQTT: connection refused: %s", reason_code)
            return
        self.connected = True
        log.info("MQTT: connected; publishing to %s", self.counts_topic)
        client.publish(self.status_topic, "online", qos=1, retain=True)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        if self.connected:
            log.warning("MQTT: disconnected (%s); will retry", reason_code)
        self.connected = False

    def publish(self, timestamp: float, series: dict[str, int]) -> None:
        if not self.connected:
            return
        payload = counts_payload(timestamp, self.device, series)
        self._client.publish(self.counts_topic, json.dumps(payload), qos=0, retain=True)

    def stop(self) -> None:
        if self.connected:
            info = self._client.publish(self.status_topic, "offline", qos=1, retain=True)
            info.wait_for_publish(2)
        self.connected = False  # so the disconnect below is not logged as a failure
        self._client.disconnect()
        self._client.loop_stop()
