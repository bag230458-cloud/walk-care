from __future__ import annotations

from typing import Any

from app.analysis import service
from app.core import db

RECOMPUTE_INTERVAL_S = 60.0


def run_recompute_recent(conn: Any | None = None) -> int:
    if conn is not None:
        return service.recompute_recent(conn)
    with db.tx() as connection:
        return service.recompute_recent(connection)


JOBS = [(RECOMPUTE_INTERVAL_S, run_recompute_recent)]
