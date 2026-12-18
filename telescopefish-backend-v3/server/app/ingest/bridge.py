"""Mirror batches accepted by the standalone GPS trial server (8014 SQLite) into v3.

The slipper firmware keeps posting to 8014 so the GPS trial screen still works.
This bridge reads new rows from that SQLite store and passes the same v3 batch
payload through the normal device auth/consent/dedup ingest path. v3 dedupes by
(device_id, boot, seq), and already-received rows are skipped before calling
ingest, so polling/restarts never create duplicate batches.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Any

from app.core import db
from app.core.errors import ApiError
from app.ingest import service as ingest_service

logger = logging.getLogger(__name__)

BRIDGE_INTERVAL_S = 1.0
READ_LIMIT = 500
_LAST_BATCH_ID: dict[str, int] = {}


def reset_bridge_state() -> None:
    _LAST_BATCH_ID.clear()


def _device_keys() -> dict[str, str]:
    keys: dict[str, str] = {}
    for item in os.environ.get("DEVICE_KEYS", "").split(","):
        token = item.strip()
        if not token or ":" not in token:
            continue
        device_id, key = token.split(":", 1)
        if device_id.strip() and key.strip():
            keys[device_id.strip()] = key.strip()
    return keys


def _load_rows(path: Path, after_id: int) -> list[sqlite3.Row]:
    connection = sqlite3.connect(str(path), timeout=2.0)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(
            """
            SELECT id, device_id, side, elder_id, boot, seq, t0_ms, clock, fw, rssi,
                   samples_json, events_json, minute_json, alert_json
            FROM batches
            WHERE id > ?
            ORDER BY id
            LIMIT ?
            """,
            (after_id, READ_LIMIT),
        ).fetchall()
    finally:
        connection.close()


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    def _json(raw: Any) -> Any:
        if raw is None or raw == "":
            return None
        return json.loads(raw)

    return {
        "device_id": row["device_id"],
        "side": row["side"],
        "fw": row["fw"] or "",
        "boot": int(row["boot"]),
        "hz": 50,
        "seq": int(row["seq"]),
        "t0_ms": int(row["t0_ms"]),
        "clock": row["clock"],
        "rssi": int(row["rssi"]) if row["rssi"] is not None else 0,
        "samples": _json(row["samples_json"]),
        "events": _json(row["events_json"]) or [],
        "minute": _json(row["minute_json"]),
        "alert": _json(row["alert_json"]),
    }


def sync_once(conn: Any, db_path: str | Path) -> dict[str, int]:
    """Copy new SQLite batches into the given v3 connection once."""
    path = Path(db_path).expanduser().resolve()
    result = {"read": 0, "stored": 0, "skipped": 0, "duplicates": 0, "errors": 0}
    if not path.is_file():
        return result
    after_id = _LAST_BATCH_ID.get(str(path), 0)
    rows = _load_rows(path, after_id)
    if not rows:
        return result
    keys = _device_keys()
    for row in rows:
        batch_id = int(row["id"])
        result["read"] += 1
        try:
            device = conn.execute(
                "SELECT device_id, elder_id, side FROM devices WHERE device_id = %s",
                (row["device_id"],),
            ).fetchone()
            if (
                device is None
                or device["side"] != row["side"]
                or int(device["elder_id"]) != int(row["elder_id"])
                or row["device_id"] not in keys
            ):
                result["skipped"] += 1
                conn.commit()
                _LAST_BATCH_ID[str(path)] = batch_id
                continue
            already = conn.execute(
                "SELECT 1 FROM ingest_receipts WHERE device_id = %s AND boot = %s AND seq = %s",
                (row["device_id"], int(row["boot"]), int(row["seq"])),
            ).fetchone()
            if already is not None:
                result["skipped"] += 1
                conn.commit()
                _LAST_BATCH_ID[str(path)] = batch_id
                continue
            response = ingest_service.receive_batch(conn, _payload(row), keys[row["device_id"]])
            if response.get("duplicate"):
                result["duplicates"] += 1
            elif response.get("stored"):
                result["stored"] += 1
            else:
                result["skipped"] += 1
            conn.commit()
        except ApiError as exc:
            conn.rollback()
            result["errors"] += 1
            logger.warning("gps bridge rejected batch id=%s code=%s", batch_id, exc.code)
        except Exception:
            conn.rollback()
            result["errors"] += 1
            logger.exception("gps bridge failed batch id=%s", batch_id)
        _LAST_BATCH_ID[str(path)] = batch_id
    return result


def sync_from_gps_db() -> dict[str, Any]:
    path = os.environ.get("GPS_BRIDGE_DB", "").strip()
    if not path:
        return {"enabled": False, "read": 0, "stored": 0, "skipped": 0, "duplicates": 0, "errors": 0}
    if not Path(path).expanduser().is_file():
        return {"enabled": True, "read": 0, "stored": 0, "skipped": 0, "duplicates": 0, "errors": 0}
    try:
        with db.tx() as conn:
            summary = sync_once(conn, path)
    except Exception:
        logger.exception("gps bridge sync failed")
        return {"enabled": True, "read": 0, "stored": 0, "skipped": 0, "duplicates": 0, "errors": 1}
    return {"enabled": True, **summary}
