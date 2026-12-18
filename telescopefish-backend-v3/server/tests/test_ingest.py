"""Synthetic verification of v3 slipper ingest and /live query.

All batches here are synthetic test signals, not real device measurements.
"""
from __future__ import annotations

import pytest

from app.analysis import service as analysis_service
from app.cases import service as cases_service
from app.ingest import jobs as ingest_jobs
from app.ingest import service as ingest_service

KEYS = {"SL01-L": "b01-v3-test-left-key", "SL01-R": "b01-v3-test-right-key"}


@pytest.fixture(autouse=True)
def reset_ingest_memory():
    ingest_service.reset_memory_state()
    yield
    ingest_service.reset_memory_state()


@pytest.fixture
def clock(monkeypatch):
    state = {"now": 1_800_000_000_000}
    monkeypatch.setattr(ingest_service, "_now_ms", lambda: state["now"])
    return state


def batch(
    *,
    side="L",
    seq=1,
    t0_ms=None,
    clock="ntp",
    boot=1001,
    samples=None,
    events=None,
    minute=None,
    alert=None,
    device_id=None,
    hz=50,
):
    if device_id is None:
        device_id = f"SL01-{side}"
    if t0_ms is None:
        t0_ms = (1_800_000_000_000 - 980) if clock == "ntp" else 100_000
    if samples is None:
        samples = [[i * 20, 0, 0, 4096, 0, 0, 0, 100 + i, 50 + i] for i in range(50)]
    return {
        "device_id": device_id,
        "side": side,
        "fw": "1.0.0",
        "boot": boot,
        "hz": hz,
        "seq": seq,
        "t0_ms": t0_ms,
        "clock": clock,
        "rssi": -61,
        "samples": samples,
        "events": events or [],
        "minute": minute,
        "alert": alert,
    }


def post(client, payload, key=None):
    side = payload.get("side", "L")
    if key is None:
        key = KEYS.get(payload.get("device_id") or f"SL01-{side}")
    headers = {"X-Device-Key": key} if key is not None else {}
    return client.post("/api/v1/ingest/batch", json=payload, headers=headers)


def walk_batch(*, t0_ms, side="L", seq=1, boot=1001, heel=100, ball=200, toe=700, clock="ntp", minute=None):
    return batch(
        side=side,
        seq=seq,
        t0_ms=t0_ms,
        clock=clock,
        boot=boot,
        events=[
            {"type": "heel_strike", "t": heel},
            {"type": "ball_load", "t": ball},
            {"type": "toe_off", "t": toe},
        ],
        minute=minute,
    )


def step_rows(conn, side="L"):
    rows = conn.execute(
        "SELECT * FROM step_cycles WHERE elder_id = 9 AND side = %s ORDER BY heel_at",
        (side,),
    ).fetchall()
    conn.commit()
    return rows


def test_auth_validation_and_duplicate(client, conn, clock):
    ok = post(client, batch(t0_ms=clock["now"] - 980, seq=1))
    assert ok.status_code == 200 and ok.json()["stored"] is True and ok.json()["duplicate"] is False
    again = post(client, batch(t0_ms=clock["now"] - 980, seq=1))
    assert again.status_code == 200 and again.json()["stored"] is True and again.json()["duplicate"] is True
    # duplicate did not add a second batch/receipt
    assert conn.execute("SELECT count(*) AS n FROM gait_batches").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM ingest_receipts").fetchone()["n"] == 1
    conn.commit()

    wrong = post(client, batch(seq=2), key="wrong-key")
    unknown = post(client, batch(seq=2, device_id="SL99-L"), key="some-key")
    missing = post(client, batch(seq=2), key="")
    assert wrong.status_code == 401 and unknown.status_code == 401 and missing.status_code == 401
    assert wrong.json()["error"]["code"] == "UNAUTHORIZED"
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]

    assert post(client, batch(seq=2, side="R", device_id="SL01-L")).status_code == 400  # side mismatch
    assert post(client, batch(seq=2, hz=64)).status_code == 400
    bad_row = batch(seq=2)
    bad_row["samples"][0] = [0, 1, 2]
    assert post(client, bad_row).status_code == 400
    mixed_null = batch(seq=2)
    mixed_null["samples"][0] = [0, None, 0, 4096, 0, 0, 0, 100, 50]
    assert post(client, mixed_null).status_code == 400
    decreasing = batch(seq=2)
    decreasing["samples"][1][0] = 5
    decreasing["samples"][0][0] = 20
    assert post(client, decreasing).status_code == 400
    bad_fsr = batch(seq=2)
    bad_fsr["samples"][0][7] = 4096
    assert post(client, bad_fsr).status_code == 400


def test_consent_withdrawn_stores_nothing_and_clears_live(client, conn, clock, login):
    headers = login("worker1")
    assert post(client, batch(t0_ms=clock["now"] - 980, seq=1)).json()["stored"] is True
    live = client.get("/api/v1/elders/9/live", headers=headers).json()
    assert live["L"] is not None

    worker_id = conn.execute("SELECT id FROM users WHERE username = 'worker1'").fetchone()["id"]
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (9, 'gait', false, %s, now())",
        (worker_id,),
    )
    conn.commit()
    before = {
        t: conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"]
        for t in ("gait_batches", "ingest_receipts", "step_cycles", "minute_stats")
    }
    conn.commit()
    resp = post(client, batch(t0_ms=clock["now"] - 980, seq=2, minute={"start_ms": clock["now"] - 60_000, "steps": 3, "still_s": 1, "worn": True}))
    assert resp.status_code == 200 and resp.json() == {"stored": False, "reason": "consent_withdrawn"}
    for table, count in before.items():
        assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == count
    conn.commit()
    live = client.get("/api/v1/elders/9/live", headers=headers).json()
    assert live["L"] is None and live["R"] is None


def test_step_across_two_batches_and_boundary_rules(client, conn, clock):
    t0 = clock["now"] - 1000
    first = batch(seq=1, t0_ms=t0, events=[{"type": "heel_strike", "t": 900}])
    second = batch(
        seq=2,
        t0_ms=t0 + 1000,
        events=[{"type": "ball_load", "t": 0}, {"type": "toe_off", "t": 300}],
    )
    assert post(client, first).status_code == 200
    assert post(client, second).status_code == 200
    rows = step_rows(conn)
    assert len(rows) == 1
    row = rows[0]
    assert row["stance_ms"] == 400
    assert row["heel_to_ball_ms"] == 100
    assert row["stride_ms"] is None
    assert row["peak_heel"] == 149 and row["peak_ball"] == 99


def test_missing_gap_and_ball_first_do_not_invent_stride(client, conn, clock):
    t0 = clock["now"] - 5000
    assert post(client, walk_batch(t0_ms=t0, seq=1)).status_code == 200
    # Batch 2 is missing: gap > 200ms resets the previous heel -> stride null.
    assert post(client, walk_batch(t0_ms=t0 + 4000, seq=3)).status_code == 200
    rows = step_rows(conn)
    assert len(rows) == 2
    assert rows[0]["stride_ms"] is None
    assert rows[1]["stride_ms"] is None

    # Continuous batches: a toe_off without an open heel (ball-first step) clears previous heel.
    ingest_service.reset_memory_state()
    clock["now"] += 100_000
    base = clock["now"] - 3000
    assert post(client, walk_batch(t0_ms=base, seq=10)).status_code == 200
    ball_first_end = batch(seq=11, t0_ms=base + 1000, events=[{"type": "toe_off", "t": 0}])
    assert post(client, ball_first_end).status_code == 200
    assert post(client, walk_batch(t0_ms=base + 2000, seq=12)).status_code == 200
    rows = conn.execute(
        "SELECT stride_ms, stance_ms FROM step_cycles WHERE elder_id = 9 ORDER BY heel_at"
    ).fetchall()
    conn.commit()
    # First batch from this sub-case (stride null) + new step after ball-first (stride null).
    assert [r["stride_ms"] for r in rows[2:]] == [None, None]
    assert len(rows) == 4


def test_out_of_order_batch_only_updates_minute_stats(client, conn, clock):
    t0 = clock["now"] - 3000
    assert post(client, walk_batch(t0_ms=t0 + 2000, seq=2)).status_code == 200
    older = walk_batch(
        t0_ms=t0,
        seq=1,
        minute={"start_ms": t0, "steps": 7, "still_s": 2, "worn": True},
    )
    assert post(client, older).status_code == 200
    rows = step_rows(conn)
    assert len(rows) == 1
    minute = conn.execute(
        "SELECT steps, still_s, worn FROM minute_stats WHERE elder_id = 9 AND side = 'L' AND source = 'slipper'"
    ).fetchone()
    conn.commit()
    assert minute == {"steps": 7, "still_s": 2, "worn": True}


def test_reboot_new_boot_accepted_and_stride_reset(client, conn, clock):
    t0 = clock["now"] - 2000
    assert post(client, walk_batch(t0_ms=t0, boot=1001, seq=1)).status_code == 200
    assert post(client, walk_batch(t0_ms=t0 + 1000, boot=2002, seq=1)).status_code == 200
    rows = step_rows(conn)
    assert len(rows) == 2
    assert rows[1]["stride_ms"] is None
    device = conn.execute("SELECT last_boot, last_seq FROM devices WHERE device_id = 'SL01-L'").fetchone()
    conn.commit()
    assert device == {"last_boot": 2002, "last_seq": 1}


def test_uptime_alignment_and_late_resend_keep_stride(client, conn, clock):
    up0 = 100_000
    assert post(client, walk_batch(t0_ms=up0, clock="uptime", seq=1)).status_code == 200
    clock["now"] += 1000
    assert post(client, walk_batch(t0_ms=up0 + 1000, clock="uptime", seq=2)).status_code == 200
    rows = step_rows(conn)
    assert len(rows) == 2 and rows[1]["stride_ms"] == 1000

    clock["now"] += 1000
    assert post(client, walk_batch(t0_ms=up0 + 2000, clock="uptime", seq=3)).status_code == 200
    # seq 4 was measured at +3s but arrives at +6s (3s late). Offset must not change.
    clock["now"] += 3000
    assert post(client, walk_batch(t0_ms=up0 + 3000, clock="uptime", seq=4)).status_code == 200
    rows = step_rows(conn)
    stride = conn.execute(
        "SELECT stride_ms FROM step_cycles WHERE elder_id = 9 ORDER BY heel_at DESC LIMIT 1"
    ).fetchone()["stride_ms"]
    conn.commit()
    assert len(rows) == 4 and stride == 1000


def test_ntp_future_skew_is_corrected_by_server_time(client, conn, clock):
    future = clock["now"] + 60_000
    assert post(client, batch(seq=1, t0_ms=future, clock="ntp")).json()["stored"] is True
    stored = conn.execute("SELECT t0_ms FROM gait_batches WHERE seq = 1").fetchone()["t0_ms"]
    conn.commit()
    assert clock["now"] - 2000 <= stored <= clock["now"] + 2000


def test_signals_only_for_fresh_batch_and_errors_do_not_break_storage(client, conn, clock, monkeypatch):
    calls = []

    def fake_ensure_case(conn, elder_id, trigger, score_id=None, event_key=None, text=None):
        calls.append((elder_id, trigger, score_id, event_key, text))
        return 1

    monkeypatch.setattr(cases_service, "ensure_case", fake_ensure_case)
    monkeypatch.setattr(analysis_service, "check_posture", lambda conn, elder_id, source: None)

    alert = {"type": "no_motion", "still_s": 120}
    stale = batch(seq=1, t0_ms=clock["now"] - 16_000, alert=alert)
    assert post(client, stale).status_code == 200
    assert calls == []
    assert conn.execute("SELECT count(*) AS n FROM gait_batches WHERE seq = 1").fetchone()["n"] == 1
    conn.commit()

    fresh = batch(seq=2, t0_ms=clock["now"] - 980, alert=alert)
    assert post(client, fresh).status_code == 200
    assert calls == [(9, "edge_alert", None, "no_motion:SL01-L:1001:2", "오래 움직임이 없음")]

    def posture(*args, **kwargs):
        return {"event_key": "posture:L:12345", "text": "자세 변화와 하중 감소 · 안부 확인 요청"}

    monkeypatch.setattr(analysis_service, "check_posture", posture)
    assert post(client, batch(seq=3, t0_ms=clock["now"] - 980)).status_code == 200
    assert calls[-1] == (9, "posture", None, "posture:L:12345", "자세 변화와 하중 감소 · 안부 확인 요청")

    def boom(*args, **kwargs):
        raise RuntimeError("signal failure")

    monkeypatch.setattr(cases_service, "ensure_case", boom)
    resp = post(client, batch(seq=4, t0_ms=clock["now"] - 980, alert=alert))
    assert resp.status_code == 200 and resp.json()["stored"] is True
    assert conn.execute("SELECT count(*) AS n FROM gait_batches WHERE seq = 4").fetchone()["n"] == 1
    conn.commit()


def test_null_imu_stays_none_and_recent_buffers(client, clock):
    samples = [[i * 20, None, None, None, None, None, None, 200 + i, 100 + i] for i in range(50)]
    assert post(client, batch(t0_ms=clock["now"] - 980, seq=1, samples=samples)).status_code == 200
    raw = ingest_service.recent_raw(9, "slipper", 60)
    assert len(raw["L"]) == 50 and raw["R"] == []
    assert raw["L"][0]["ax"] is None and raw["L"][0]["az"] is None
    assert raw["L"][0]["heel"] == 200 and raw["L"][0]["ball"] == 100
    fsr = ingest_service.recent_fsr(9, "slipper", 60)
    assert fsr["L"] is not None and len(fsr["L"]["heel"]) == 50
    assert fsr["R"] is None


def test_live_query_one_side_stale_downsample_saturation_and_access_log(client, conn, clock, login):
    headers = login("worker1")
    empty = client.get("/api/v1/elders/9/live", headers=headers)
    assert empty.status_code == 200
    body = empty.json()
    assert body["hz"] == 25 and body["window_s"] == 10
    assert body["source"] == "slipper" and body["received_at"] is None
    assert body["L"] is None and body["R"] is None and body["deviation"] is None

    samples = [[i * 20, 0, 0, 4096, 0, 0, 0, 100, 50] for i in range(50)]
    samples[5][7] = 4095  # saturation is preserved as raw 4095, never clamped or zeroed
    assert post(client, batch(t0_ms=clock["now"] - 980, seq=1, samples=samples)).status_code == 200
    live = client.get("/api/v1/elders/9/live", headers=headers).json()
    assert live["source"] == "slipper" and live["received_at"] is not None
    assert live["R"] is None and live["L"] is not None
    assert len(live["L"]["heel"]) == 25 and len(live["L"]["ball"]) == 25
    assert max(live["L"]["heel"]) == 4095

    # second poll within 60s must not add another access_log row
    client.get("/api/v1/elders/9/live", headers=headers)
    worker_id = conn.execute("SELECT id FROM users WHERE username = 'worker1'").fetchone()["id"]
    logs = conn.execute(
        "SELECT count(*) AS n FROM access_logs WHERE user_id = %s AND target_type = 'elder' AND target_id = 9",
        (worker_id,),
    ).fetchone()["n"]
    conn.commit()
    assert logs == 1

    clock["now"] += 4000  # > 3s freshness window: both sides become null, not old data
    stale = client.get("/api/v1/elders/9/live", headers=headers).json()
    assert stale["L"] is None and stale["R"] is None

    guardian = login("guardian1")
    assert client.get("/api/v1/elders/9/live", headers=guardian).status_code == 403
    assert client.get("/api/v1/elders/9/live").status_code == 401


def test_collection_status_none_before_first_receipt_then_ok(client, clock, login):
    headers = login("worker1")
    empty = client.get("/api/v1/elders/9", headers=headers).json()
    assert empty["collection"] == {"status": "none", "last_received_at": None}
    assert post(client, batch(t0_ms=clock["now"] - 980, seq=1)).status_code == 200
    received = client.get("/api/v1/elders/9", headers=headers).json()
    assert received["collection"]["status"] == "ok"
    assert received["collection"]["last_received_at"] is not None


def test_minute_stats_replace_not_add(client, conn, clock):
    start = clock["now"] - 60_000
    start -= start % 60_000
    first = batch(seq=1, t0_ms=clock["now"] - 980, minute={"start_ms": start, "steps": 10, "still_s": 1, "worn": True})
    second = batch(seq=2, t0_ms=clock["now"] - 980, minute={"start_ms": start, "steps": 12, "still_s": 2, "worn": False})
    assert post(client, first).status_code == 200
    assert post(client, second).status_code == 200
    rows = conn.execute(
        "SELECT steps, still_s, worn FROM minute_stats WHERE elder_id = 9 AND side = 'L' AND source = 'slipper'"
    ).fetchall()
    conn.commit()
    assert rows == [{"steps": 12, "still_s": 2, "worn": False}]


def test_ingest_never_fabricates_daily_baseline_scores_or_profiles(client, conn, clock):
    for seq in (1, 2):
        payload = walk_batch(
            t0_ms=clock["now"] - 980,
            seq=seq,
            minute={"start_ms": clock["now"] - 60_000, "steps": 10, "still_s": 1, "worn": True},
        )
        assert post(client, payload).status_code == 200
    for table in ("daily_metrics", "baselines", "care_scores", "gait_profiles"):
        assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0, table
    # Virtual elder B is never mixed into 9's slipper ingest.
    assert conn.execute(
        "SELECT count(*) AS n FROM minute_stats WHERE elder_id = 2"
    ).fetchone()["n"] == 0
    conn.commit()


def test_raw_batch_cleanup_keeps_receipts_and_duplicate_guard(client, conn, clock):
    assert post(client, walk_batch(t0_ms=clock["now"] - 3000, seq=1)).status_code == 200
    assert post(client, walk_batch(t0_ms=clock["now"] - 1000, seq=2)).status_code == 200
    conn.execute(
        "UPDATE gait_batches SET received_at = now() - interval '7 hours' WHERE seq = 1"
    )
    conn.commit()
    deleted = ingest_jobs.cleanup_old_batches(conn)
    conn.commit()
    assert deleted == 1
    assert conn.execute("SELECT seq FROM gait_batches").fetchall() == [{"seq": 2}]
    assert conn.execute("SELECT count(*) AS n FROM ingest_receipts").fetchone()["n"] == 2
    conn.commit()
    steps_before = len(step_rows(conn))
    replay = post(client, walk_batch(t0_ms=clock["now"] - 3000, seq=1))
    assert replay.status_code == 200 and replay.json()["duplicate"] is True
    assert len(step_rows(conn)) == steps_before


# ---------------------------------------------------------------------------
# Live-quality and synced bilateral gate tests (synthetic only)
# ---------------------------------------------------------------------------

def two_step_events(side: str):
    if side == "L":
        return [
            {"type": "heel_strike", "t": 100}, {"type": "ball_load", "t": 200}, {"type": "toe_off", "t": 500},
            {"type": "heel_strike", "t": 600}, {"type": "ball_load", "t": 700}, {"type": "toe_off", "t": 980},
        ]
    return [
        {"type": "heel_strike", "t": 100}, {"type": "ball_load", "t": 180}, {"type": "toe_off", "t": 400},
        {"type": "heel_strike", "t": 500}, {"type": "ball_load", "t": 580}, {"type": "toe_off", "t": 800},
    ]


def live(client, headers, elder_id=9):
    response = client.get(f"/api/v1/elders/{elder_id}/live", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_live_quality_one_side_clock_mismatch_and_non_recommendation(client, clock, login):
    headers = login("worker1")
    t0 = clock["now"] - 980
    assert post(client, batch(side="L", seq=1, t0_ms=t0)).status_code == 200
    first = live(client, headers)
    assert first["L"] is not None and first["R"] is None
    q = first["quality"]
    assert q["source"] == "slipper"
    assert q["recommendation_eligible"] is False and q["rag_eligible"] is False
    assert q["measurement_validation"]["status"] == "unvalidated"
    assert q["status"] == "limited"
    assert q["sides"]["L"]["connected"] is True
    assert q["sides"]["L"]["status"] == "connected"
    assert q["sides"]["L"]["quality"] == "ok"
    assert q["sides"]["L"]["last_received_at"] is not None
    assert q["sides"]["L"]["recent"]["sample_count"] == 50
    assert q["sides"]["L"]["last_seq"] == 1
    assert q["sides"]["R"]["connected"] is False
    assert q["sides"]["R"]["status"] == "missing"
    assert q["clock_sync"]["verified"] is False
    assert q["clock_sync"]["status"] == "one_side_unavailable"
    assert q["clock_sync"]["reason"] == "right_not_connected"
    assert q["bilateral"]["available"] is False
    assert q["bilateral"]["reason"] == "right_not_connected"
    assert "measurement_unvalidated_for_recommendation" in q["hold_reasons"]
    assert "profile_not_trained" in q["hold_reasons"]
    assert any(reason.startswith("right_") for reason in q["hold_reasons"])

    # Right foot uses uptime while left uses NTP -> must not be treated as cross-foot synced.
    right_up = walk_batch(t0_ms=100_000, side="R", seq=1, boot=2002, clock="uptime")
    assert post(client, right_up).status_code == 200
    mismatch = live(client, headers)
    assert mismatch["L"] is not None and mismatch["R"] is not None
    mq = mismatch["quality"]
    assert mq["sides"]["L"]["effective_clock"] == "ntp"
    assert mq["sides"]["R"]["effective_clock"] == "uptime"
    assert mq["clock_sync"]["verified"] is False
    assert mq["clock_sync"]["status"] == "mismatch"
    assert mq["clock_sync"]["reason"] == "left_right_clock_modes_differ"
    assert mq["bilateral"]["available"] is False
    assert mq["bilateral"]["status"] == "not_compared"
    assert mq["bilateral"]["reason"] == "left_right_clock_modes_differ"
    assert mq["bilateral"]["rag_eligible"] is False
    assert any("bilateral_not_compared" in reason for reason in mq["hold_reasons"])


def test_live_quality_bilateral_only_for_synced_ntp_but_never_recommendation_eligible(client, clock, login):
    headers = login("worker1")
    t0 = clock["now"] - 980
    for side in ("L", "R"):
        payload = batch(side=side, seq=1, t0_ms=t0, events=two_step_events(side))
        assert post(client, payload).status_code == 200
    body = live(client, headers)
    q = body["quality"]
    assert body["L"] is not None and body["R"] is not None
    assert q["status"] == "ok"
    assert q["sides"]["L"]["quality"] == "ok" and q["sides"]["R"]["quality"] == "ok"
    assert q["sides"]["L"]["recent"]["sample_count"] == 50
    assert q["sides"]["R"]["recent"]["sample_count"] == 50
    assert q["clock_sync"]["verified"] is True
    assert q["clock_sync"]["status"] == "verified"
    assert q["clock_sync"]["last_sample_offset_ms"] == 0
    bilateral = q["bilateral"]
    assert bilateral["available"] is True
    assert bilateral["status"] == "limited"
    assert bilateral["sync_verified"] is True
    assert bilateral["left_steps"] == 2 and bilateral["right_steps"] == 2
    assert bilateral["left_mean_stance_ms"] == pytest.approx(390.0)
    assert bilateral["right_mean_stance_ms"] == pytest.approx(300.0)
    assert bilateral["stance_difference_ms"] == pytest.approx(90.0)
    assert bilateral["stance_difference_pct"] == pytest.approx(90.0 / 390.0 * 100.0)
    assert bilateral["quality"] == "limited"
    assert bilateral["rag_eligible"] is False
    assert bilateral["recommendation_eligible"] is False
    assert bilateral["validated_for_recommendation"] is False
    assert q["recommendation_eligible"] is False
    assert q["rag_eligible"] is False
    assert q["measurement_validation"]["status"] == "unvalidated"
    assert "measurement_unvalidated_for_recommendation" in q["hold_reasons"]
    assert "profile_not_trained" in q["hold_reasons"]
    assert body["deviation"] is None


def test_live_quality_bilateral_insufficient_steps(client, clock, login):
    headers = login("worker1")
    t0 = clock["now"] - 980
    for side in ("L", "R"):
        assert post(client, batch(side=side, seq=1, t0_ms=t0)).status_code == 200
    q = live(client, headers)["quality"]
    assert q["clock_sync"]["verified"] is True
    assert q["bilateral"]["available"] is False
    assert q["bilateral"]["status"] == "insufficient_steps"
    assert q["bilateral"]["reason"] == "fewer_than_two_completed_steps_each_side"
    assert q["bilateral"]["left_steps"] == 0 and q["bilateral"]["right_steps"] == 0
    assert q["bilateral"]["stance_difference_ms"] is None
    assert any("bilateral_insufficient_steps" in reason for reason in q["hold_reasons"])


def test_live_quality_retransmission_out_of_order_reboot_sequence_gap(client, conn, clock, login):
    headers = login("worker1")
    now = clock["now"]
    assert post(client, batch(seq=1, t0_ms=now - 980)).status_code == 200
    clean = live(client, headers)["quality"]["sides"]["L"]
    assert clean["quality"] == "ok" and clean["issues"] == []
    assert clean["retransmission"]["duplicate_retransmissions"] == 0

    dup = post(client, batch(seq=1, t0_ms=now - 980))
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    after_dup = live(client, headers)["quality"]["sides"]["L"]
    assert after_dup["retransmission"]["duplicate_retransmissions"] == 1
    assert after_dup["retransmission"]["last_at"] is not None
    assert after_dup["quality"] == "ok" and after_dup["issues"] == []

    partial_samples = [[i * 20, 0, 0, 4096, 0, 0, 0, 100 + i, 50 + i] for i in range(25)]
    partial = post(client, batch(seq=2, t0_ms=now - 500, samples=partial_samples))
    assert partial.status_code == 200 and partial.json()["duplicate"] is False
    after_partial = live(client, headers)["quality"]["sides"]["L"]
    assert "partial_batch" in after_partial["issues"]
    assert "missing_samples" in after_partial["issues"]
    assert after_partial["session_counts"]["partial_batches"] == 1
    assert after_partial["session_counts"]["missing_sample_rows"] == 25
    assert after_partial["quality"] == "limited"

    gap_batch = post(client, batch(seq=5, t0_ms=now - 480))
    assert gap_batch.status_code == 200 and gap_batch.json()["duplicate"] is False
    after_gap = live(client, headers)["quality"]["sides"]["L"]
    assert "sequence_gap" in after_gap["issues"]
    assert after_gap["sequence_gap"]["missing_packages"] == 2
    assert after_gap["sequence_gap"]["batches"] == 1

    older = post(client, batch(seq=3, t0_ms=now - 900))
    assert older.status_code == 200 and older.json()["duplicate"] is False
    after_ooo = live(client, headers)["quality"]["sides"]["L"]
    assert "out_of_order" in after_ooo["issues"]
    assert after_ooo["out_of_order"]["count"] == 1
    assert after_ooo["out_of_order"]["last_seq"] == 3
    device = conn.execute("SELECT last_seq FROM devices WHERE device_id = 'SL01-L'").fetchone()
    assert device["last_seq"] == 5
    conn.rollback()

    reboot = post(
        client,
        batch(seq=1, boot=2002, t0_ms=now - 980, events=[{"type": "heel_strike", "t": 100}, {"type": "toe_off", "t": 500}]),
    )
    assert reboot.status_code == 200
    after_reboot = live(client, headers)["quality"]["sides"]["L"]
    assert "reboot_detected" in after_reboot["issues"]
    assert after_reboot["reboot"]["detected_recent"] is True
    assert after_reboot["reboot"]["count"] == 1
    assert after_reboot["reboot"]["last_boot"] == 2002
    steps = conn.execute("SELECT count(*) AS n FROM step_cycles WHERE elder_id = 9").fetchone()["n"]
    conn.rollback()
    # out-of-order batch did not create a step; only the reboot batch's single valid step exists.
    assert steps == 1


def test_live_quality_stale_recovery_and_one_second_refresh(client, clock, login):
    headers = login("worker1")
    base = clock["now"]
    assert post(client, batch(side="L", seq=1, t0_ms=base - 980)).status_code == 200
    assert post(client, batch(side="R", seq=1, t0_ms=base - 980)).status_code == 200
    first = live(client, headers)
    assert first["quality"]["status"] == "ok" and first["quality"]["clock_sync"]["verified"] is True
    first_received = first["received_at"]

    clock["now"] = base + 1000
    samples_l = [[i * 20, 0, 0, 4096, 0, 0, 0, 3000, 100] for i in range(50)]
    samples_r = [[i * 20, 0, 0, 4096, 0, 0, 0, 3000, 100] for i in range(50)]
    assert post(client, batch(side="L", seq=2, t0_ms=clock["now"] - 980, samples=samples_l)).status_code == 200
    assert post(client, batch(side="R", seq=2, t0_ms=clock["now"] - 980, samples=samples_r)).status_code == 200
    refreshed = live(client, headers)
    assert refreshed["received_at"] != first_received
    assert max(refreshed["L"]["heel"]) == 3000 and max(refreshed["R"]["heel"]) == 3000
    assert refreshed["quality"]["sides"]["L"]["last_seq"] == 2
    assert refreshed["quality"]["sides"]["R"]["last_seq"] == 2

    clock["now"] += 4000
    stale = live(client, headers)
    assert stale["L"] is None and stale["R"] is None
    assert stale["quality"]["status"] == "stale"
    assert stale["quality"]["sides"]["L"]["connected"] is False
    assert stale["quality"]["sides"]["L"]["status"] == "stale"
    assert "no_recent_data" in stale["quality"]["sides"]["L"]["issues"]
    assert stale["quality"]["bilateral"]["available"] is False
    assert stale["quality"]["bilateral"]["status"] == "not_compared"
    assert stale["received_at"] == refreshed["received_at"]

    samples_l2 = [[i * 20, 0, 0, 4096, 0, 0, 0, 3500, 100] for i in range(50)]
    samples_r2 = [[i * 20, 0, 0, 4096, 0, 0, 0, 3500, 100] for i in range(50)]
    assert post(client, batch(side="L", seq=3, t0_ms=clock["now"] - 980, samples=samples_l2)).status_code == 200
    assert post(client, batch(side="R", seq=3, t0_ms=clock["now"] - 980, samples=samples_r2)).status_code == 200
    recovered = live(client, headers)
    assert recovered["L"] is not None and recovered["R"] is not None
    assert max(recovered["L"]["heel"]) == 3500 and max(recovered["R"]["heel"]) == 3500
    assert recovered["quality"]["sides"]["L"]["connected"] is True
    assert recovered["quality"]["sides"]["R"]["connected"] is True
    assert "batch_gap" in recovered["quality"]["sides"]["L"]["issues"]
    assert recovered["quality"]["bilateral"]["available"] is False


def test_live_quality_saturation_imu_missing_and_future_ntp_clock(client, clock, login):
    headers = login("worker1")
    now = clock["now"]
    one_sat = [[i * 20, 0, 0, 4096, 0, 0, 0, 100, 50] for i in range(50)]
    one_sat[5][7] = 4095
    assert post(client, batch(seq=1, t0_ms=now - 980, samples=one_sat)).status_code == 200
    q = live(client, headers)["quality"]["sides"]["L"]
    assert q["pressure_saturation"]["state"] == "brief"
    assert q["pressure_saturation"]["heel_ratio"] == pytest.approx(1 / 50)
    assert "brief_pressure_saturation" in q["issues"]
    assert q["quality"] == "limited"

    ingest_service.reset_memory_state()
    clock["now"] = now + 1000
    high_sat = [[i * 20, 0, 0, 4096, 0, 0, 0, 100, 50] for i in range(50)]
    for i in range(10):
        high_sat[i][7] = 4095
    assert post(client, batch(seq=2, t0_ms=clock["now"] - 980, samples=high_sat)).status_code == 200
    q2 = live(client, headers)["quality"]["sides"]["L"]
    assert q2["pressure_saturation"]["state"] == "high"
    assert q2["pressure_saturation"]["heel_ratio"] == pytest.approx(0.2)
    assert q2["pressure_saturation"]["heel_max"] == 4095
    assert "pressure_saturation_high" in q2["issues"]

    ingest_service.reset_memory_state()
    clock["now"] += 1000
    no_imu = [[i * 20, None, None, None, None, None, None, 100, 50] for i in range(50)]
    assert post(client, batch(seq=3, t0_ms=clock["now"] - 980, samples=no_imu)).status_code == 200
    q3 = live(client, headers)["quality"]["sides"]["L"]
    assert "imu_missing" in q3["issues"]
    assert q3["session_counts"]["imu_missing_rows"] == 50
    assert q3["recent"]["heel_max"] == 100

    ingest_service.reset_memory_state()
    clock["now"] += 1000
    future = clock["now"] + 60_000
    assert post(client, batch(seq=4, t0_ms=future, clock="ntp")).status_code == 200
    q4 = live(client, headers)["quality"]["sides"]["L"]
    assert q4["last_clock"] == "ntp"
    assert q4["effective_clock"] == "uptime"
    assert "clock_anomaly" in q4["issues"]
    assert q4["clock_anomaly"]["count"] == 1
    assert q4["clock_anomaly"]["reason"]
    assert q4["last_sample_at"] is not None


def test_live_reference_cnn_lstm_is_separate_and_never_recommendation_eligible(client, clock, login):
    from app.analysis import reference
    headers = login("worker1")
    now = clock["now"]
    for side in ("L", "R"):
        assert post(client, batch(side=side, seq=1, t0_ms=now - 1980)).status_code == 200
        assert post(client, batch(side=side, seq=2, t0_ms=now - 980)).status_code == 200
    body = live(client, headers)
    ref = body["reference_analysis"]
    assert ref["reference_only"] is True
    assert ref["validated_for_recommendation"] is False
    assert ref["rag_eligible"] is False
    assert body["quality"]["recommendation_eligible"] is False
    assert body["quality"]["rag_eligible"] is False
    if reference._worker_python().is_file() and reference.DUAL_MODEL.is_file():
        assert ref["status"] in ("reference_only", "hold"), ref
        assert ref["model"] == "legacy_dual_foot_cnn_lstm_12ch"
        assert set(ref["probabilities"]) == {"standing", "walking"}
        assert ref["input_contract"]["sample_rate_hz"] == 50
        assert ref["input_contract"]["window_samples"] == 100
        assert "gravity included" in ref["input_contract"]["units"]["accel"]
