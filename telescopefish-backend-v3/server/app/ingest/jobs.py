from __future__ import annotations

from typing import Any

from app.core import db
from app.ingest import bridge

CLEANUP_INTERVAL_S = 600.0
BRIDGE_INTERVAL_S = bridge.BRIDGE_INTERVAL_S
RAW_RETENTION_HOURS = 6


def _delete_old(conn: Any) -> int:
    rows = conn.execute(
        "DELETE FROM gait_batches "
        "WHERE received_at < now() - make_interval(hours => %s) "
        "AND processed_at IS NOT NULL "
        "RETURNING id",
        (RAW_RETENTION_HOURS,),
    ).fetchall()
    return len(rows)


def cleanup_old_batches(conn: Any | None = None) -> int:
    """Delete raw gait_batches older than 6 hours; ingest_receipts are kept forever."""
    if conn is not None:
        return _delete_old(conn)
    with db.tx() as connection:
        return _delete_old(connection)


JOBS = [(CLEANUP_INTERVAL_S, cleanup_old_batches), (BRIDGE_INTERVAL_S, bridge.sync_from_gps_db)]
