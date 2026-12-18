"""Scope checks for analysis service touched by the ingest/live session."""
from __future__ import annotations

from app.analysis import service as analysis_service


def test_live_deviation_is_none_without_verified_profile(conn):
    # No profile has been learned; the API must not invent a gait deviation value.
    assert analysis_service.live_deviation(conn, 9, "slipper") is None
    assert analysis_service.live_deviation(conn, 9, "virtual") is None
    conn.rollback()
