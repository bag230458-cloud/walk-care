from __future__ import annotations

from typing import Any

from .slipper import normalize_packet

SENSOR_FORMAT_VERSION = "v1"


def adapt_sensor_packet(payload: Any, *, default_device_pair_id: str | None = None) -> tuple[dict[str, Any] | None, list[str]]:
    if not isinstance(payload, dict):
        return None, ["패킷이 객체가 아님"]
    packet = dict(payload)
    if default_device_pair_id is not None and not packet.get("device_pair_id"):
        packet["device_pair_id"] = default_device_pair_id
    return normalize_packet(packet)
