"""Synthetic fall-suspicion detector and end-to-end alert state tests.

All sensor waveforms here are synthetic; none is a real measurement.
"""
from __future__ import annotations

import numpy as np
import pytest

from app.analysis import service as analysis_service
from app.falls import service as fall_service
from app.falls.detector import FallConfig, detect_fall
from app.ingest import service as ingest_service

BASE_MS = 1_800_000_000_000
GYRO_LSB_PER_DPS = 65.5


def _raw_gyro(rad_s: float) -> int:
    return int(round(rad_s * GYRO_LSB_PER_DPS * 180.0 / np.pi))


def _rows(
    *,
    duration_ms: int = 6000,
    pressure: int = 1500,
    gyro_peak: float = 0.05,
    spikes: list[int] | None = None,
    drop_from: int | None = None,
    drop_to: int = 0,
    saturation: tuple[int, int] | None = None,
    imu_none_at: int | None = None,
) -> list[dict]:
    rows = []
    for ms in range(0, duration_ms + 1, 20):
        gyro = gyro_peak if spikes and ms in spikes else 0.05
        heel = pressure
        ball = pressure // 2
        if drop_from is not None and ms >= drop_from:
            heel = drop_to
            ball = drop_to
        if saturation and saturation[0] <= ms <= saturation[1]:
            heel = 4095
            ball = 4095
        row = {
            "t_ms": BASE_MS + ms,
            "ax": None if imu_none_at == ms else 0,
            "ay": None if imu_none_at == ms else 0,
            "az": None if imu_none_at == ms else 4096,
            "gx": None if imu_none_at == ms else _raw_gyro(gyro),
            "gy": None if imu_none_at == ms else 0,
            "gz": None if imu_none_at == ms else 0,
            "heel": heel,
            "ball": ball,
        }
        rows.append(row)
    return rows


def _fall_rows() -> dict[str, list[dict]]:
    return {
        "L": _rows(gyro_peak=5.5, spikes=[3000], drop_from=3100),
        "R": _rows(gyro_peak=5.0, spikes=[3000], drop_from=3100),
    }


def _cfg(**overrides) -> FallConfig:
    values = {"dedup_cooldown_s": 120, "dedup_window_s": 120}
    values.update(overrides)
    return FallConfig(**values)


def test_normal_activity_synthetic_patterns_are_not_fall():
    now = BASE_MS + 6000 + 100
    walking = {
        "L": _rows(gyro_peak=5.0, spikes=[1000, 2000, 3000, 4000, 5000]),
        "R": _rows(gyro_peak=5.0, spikes=[1000, 2000, 3000, 4000, 5000]),
    }
    assert detect_fall(walking["L"], walking["R"], now_ms=now, config=FallConfig())["status"] == "normal"
    sitting = {
        "L": _rows(gyro_peak=0.6, spikes=[3000]),
        "R": _rows(gyro_peak=0.6, spikes=[3000]),
    }
    assert detect_fall(sitting["L"], sitting["R"], now_ms=now, config=FallConfig())["status"] == "normal"
    removed = {
        "L": _rows(gyro_peak=0.8, spikes=[3000], drop_from=3100),
        "R": _rows(gyro_peak=0.8, spikes=[3000], drop_from=3100),
    }
    assert detect_fall(removed["L"], removed["R"], now_ms=now, config=FallConfig())["status"] == "normal"
    shaking = {
        "L": _rows(gyro_peak=5.0, spikes=[2000, 2500, 3000, 3200]),
        "R": _rows(gyro_peak=5.0, spikes=[2000, 2500, 3000, 3200]),
    }
    assert detect_fall(shaking["L"], shaking["R"], now_ms=now, config=FallConfig())["status"] == "normal"


def test_fall_sequence_synthetic_is_suspected_with_evidence():
    rows = _fall_rows()
    result = detect_fall(rows["L"], rows["R"], now_ms=BASE_MS + 6100, config=FallConfig())
    assert result["status"] == "suspected"
    assert result["fall_suspected"] is True
    assert result["thresholds_validated"] is False and result["not_diagnosis"] is True
    assert result["event_key"].startswith("fall_suspected:")
    assert result["evidence"]["left"]["pressure_drop_ratio"] > 0.9
    assert result["evidence"]["right"]["quiet_ok"] is True
    assert result["evidence"]["left"]["gyro_peak_rad_s"] >= 4.0
    assert "sequence" in result["evidence"]


def test_quality_holds_for_comm_loss_saturation_and_imu_missing():
    now = BASE_MS + 6000 + 100
    rows = _fall_rows()
    assert detect_fall(rows["L"], None, now_ms=now, config=FallConfig())["status"] == "hold"
    stale = detect_fall(rows["L"], rows["R"], now_ms=BASE_MS + 9000, config=FallConfig())
    assert stale["status"] == "hold" and stale["fall_suspected"] is False
    saturated = {
        "L": _rows(gyro_peak=5.5, spikes=[3000], drop_from=3100, saturation=(0, 2500)),
        "R": _rows(gyro_peak=5.0, spikes=[3000], drop_from=3100, saturation=(0, 2500)),
    }
    sat_result = detect_fall(saturated["L"], saturated["R"], now_ms=now, config=FallConfig())
    assert sat_result["status"] == "hold"
    assert any("pressure_saturation" in reason for reason in sat_result["quality"]["L"]["reasons"])
    missing = {
        "L": _rows(gyro_peak=5.5, spikes=[3000], drop_from=3100, imu_none_at=4000),
        "R": _rows(gyro_peak=5.0, spikes=[3000], drop_from=3100),
    }
    assert detect_fall(missing["L"], missing["R"], now_ms=now, config=FallConfig())["status"] == "hold"


def _create_fall_through_service(conn, cfg=None):
    now_ms = BASE_MS + 6100
    return fall_service.evaluate_and_trigger(
        conn, 9, "slipper", config=cfg or _cfg(), now_ms=now_ms, recent_rows=_fall_rows(),
    )


def test_fall_alert_dedupe_flow_notifications_gps_and_rag_failure(client, conn, login, monkeypatch):
    created = _create_fall_through_service(conn)
    conn.commit()
    assert created["created"] is True and created["duplicate"] is False
    event = created["fall_event"]
    event_id = event["id"]
    assert event["status"] == "awaiting_elder" and event["urgent"] is True

    duplicate = _create_fall_through_service(conn)
    conn.commit()
    assert duplicate["created"] is False and duplicate["duplicate"] is True
    assert conn.execute("SELECT count(*) AS n FROM fall_events WHERE elder_id = 9").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) AS n FROM cases WHERE elder_id = 9").fetchone()["n"] == 1
    conn.rollback()

    worker = login("worker1")
    elder = login("elder1")
    guardian = login("guardian1")
    other_guardian = login("guardian2")
    worker_notif = client.get("/api/v1/notifications", headers=worker)
    elder_notif = client.get("/api/v1/notifications", headers=elder)
    guardian_notif = client.get("/api/v1/notifications", headers=guardian)
    assert worker_notif.status_code == 200 and worker_notif.json()["unread"] >= 1
    assert elder_notif.status_code == 200 and elder_notif.json()["unread"] >= 1
    assert guardian_notif.status_code == 200 and guardian_notif.json()["unread"] >= 1
    notif_count_before = conn.execute("SELECT count(*) AS n FROM notifications").fetchone()["n"]
    conn.rollback()

    listed = client.get("/api/v1/fall-events?active=true", headers=worker)
    assert listed.status_code == 200 and listed.json()["items"][0]["id"] == event_id
    assert client.get("/api/v1/fall-events", headers=guardian).status_code == 403
    assert client.get(f"/api/v1/elders/9/fall-events", headers=guardian).status_code == 200
    assert client.get(f"/api/v1/elders/9/fall-events", headers=other_guardian).status_code == 403

    # GPS is linked only with valid consent and unexpired location.
    assert client.put("/api/v1/elders/9/location-consent", json={"granted": True}, headers=elder).status_code == 200
    assert client.post("/api/v1/elders/9/location", json={"lat": 37.56, "lng": 126.97, "accuracy_m": 20}, headers=elder).status_code == 200
    with_location = client.get(f"/api/v1/fall-events/{event_id}", headers=worker).json()
    assert with_location["location"] is not None and with_location["location"]["lat"] == pytest.approx(37.56)

    # RAG failure is isolated from the already-saved alert/state.
    from app.agent import service as agent_service

    rag_calls = []

    def rag_down(*args, **kwargs):
        rag_calls.append(kwargs)
        raise RuntimeError("rag unavailable")

    monkeypatch.setattr(agent_service, "agent_ask", rag_down)
    rag = client.post(f"/api/v1/fall-events/{event_id}/rag-candidates", headers=worker)
    assert rag_calls and rag_calls[0].get("allow_llm") is False
    assert rag.status_code == 200
    assert rag.json()["rag_status"] == "failed" and rag.json()["error"] == "RuntimeError"
    still = client.get(f"/api/v1/fall-events/{event_id}", headers=worker).json()
    assert still["status"] == "awaiting_elder" and still["rag_status"] == "failed"

    # Elder self-check -> guardian confirmation -> worker handoff -> resolution.
    assert client.post(f"/api/v1/fall-events/{event_id}/guardian-response", json={"response": "ok"}, headers=guardian).status_code == 409
    ok = client.post(f"/api/v1/fall-events/{event_id}/elder-response", json={"response": "ok"}, headers=elder)
    assert ok.status_code == 200 and ok.json()["status"] == "awaiting_guardian"
    assert client.post(f"/api/v1/fall-events/{event_id}/elder-response", json={"response": "ok"}, headers=elder).status_code == 200
    help_guardian = client.post(f"/api/v1/fall-events/{event_id}/guardian-response", json={"response": "help"}, headers=guardian)
    assert help_guardian.status_code == 200 and help_guardian.json()["status"] == "escalated"
    assert help_guardian.json()["escalation_reason"] == "guardian_help"
    resolved = client.post(f"/api/v1/fall-events/{event_id}/resolve", json={"note": "확인 완료"}, headers=worker)
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    assert client.post(f"/api/v1/fall-events/{event_id}/resolve", json={"note": "재확인"}, headers=worker).status_code == 200
    conn.rollback()
    # Repeated response/duplicate event must not multiply notifications.
    assert conn.execute("SELECT count(*) AS n FROM notifications").fetchone()["n"] == notif_count_before + 2
    conn.rollback()
    client.put("/api/v1/elders/9/location-consent", json={"granted": False}, headers=elder)
    without = client.get(f"/api/v1/fall-events/{event_id}", headers=worker).json()
    assert without["location"] is None and without["location_available"] is False


def test_elder_help_escalates_immediately_and_quality_hold_creates_nothing(client, conn, login):
    created = _create_fall_through_service(conn, _cfg(dedup_cooldown_s=0))
    conn.commit()
    event_id = created["fall_event"]["id"]
    elder = login("elder1")
    worker = login("worker1")
    help_resp = client.post(f"/api/v1/fall-events/{event_id}/elder-response", json={"response": "help"}, headers=elder)
    assert help_resp.status_code == 200
    assert help_resp.json()["status"] == "escalated"
    assert help_resp.json()["escalation_reason"] == "elder_help"
    assert client.get(f"/api/v1/fall-events/{event_id}", headers=worker).json()["urgent"] is True
    assert client.post(f"/api/v1/fall-events/{event_id}/elder-response", json={"response": "help"}, headers=worker).status_code == 403
    conn.rollback()
    cases_before = conn.execute("SELECT count(*) AS n FROM cases WHERE elder_id = 9").fetchone()["n"]
    falls_before = conn.execute("SELECT count(*) AS n FROM fall_events WHERE elder_id = 9").fetchone()["n"]
    conn.rollback()
    no_trigger = fall_service.evaluate_and_trigger(
        conn, 9, "slipper", config=_cfg(), now_ms=BASE_MS + 9000,
        recent_rows={"L": _rows(), "R": _rows()},
    )
    conn.commit()
    assert no_trigger["detection"]["status"] == "hold"
    assert no_trigger["created"] is False
    assert conn.execute("SELECT count(*) AS n FROM cases WHERE elder_id = 9").fetchone()["n"] == cases_before
    assert conn.execute("SELECT count(*) AS n FROM fall_events WHERE elder_id = 9").fetchone()["n"] == falls_before
    conn.rollback()


def test_check_posture_wrapper_uses_fall_sequence(conn, monkeypatch):
    monkeypatch.setattr(ingest_service, "recent_raw", lambda elder_id, source, seconds: _fall_rows())
    monkeypatch.setattr(fall_service, "_now_ms", lambda: BASE_MS + 6100)
    first = analysis_service.check_posture(conn, 9, "slipper")
    conn.commit()
    assert first is not None
    assert first["fall_suspected"] is True
    assert first["event_key"].startswith("fall_suspected:slipper:9:")
    second = analysis_service.check_posture(conn, 9, "slipper")
    conn.commit()
    assert second is None
    assert conn.execute("SELECT count(*) AS n FROM fall_events WHERE elder_id = 9").fetchone()["n"] == 1
    conn.rollback()


def test_http_ingest_to_fall_dashboard_and_notifications_e2e(client, conn, login, monkeypatch):
    """Synthetic HTTP batches through the real ingest route -> fall event -> dashboards."""
    keys = {"SL01-L": "b01-v3-test-left-key", "SL01-R": "b01-v3-test-right-key"}
    clock = {"now": BASE_MS}

    def now_ms():
        return clock["now"]

    monkeypatch.setattr(ingest_service, "_now_ms", now_ms)
    monkeypatch.setattr(fall_service, "_now_ms", now_ms)

    def payload(side: str, batch_index: int) -> dict:
        t0 = BASE_MS + batch_index * 1000
        samples = []
        for i in range(50):
            rel = i * 20
            global_ms = batch_index * 1000 + rel
            gyro = _raw_gyro(5.5) if global_ms == 3000 else _raw_gyro(0.05)
            pressure_heel = 0 if global_ms >= 3100 else 1500
            pressure_ball = 0 if global_ms >= 3100 else 800
            samples.append([rel, 0, 0, 4096, gyro, 0, 0, pressure_heel, pressure_ball])
        return {
            "device_id": f"SL01-{side}", "side": side, "fw": "synthetic-e2e", "boot": 777001,
            "hz": 50, "seq": batch_index + 1, "t0_ms": t0, "clock": "ntp", "rssi": -50,
            "samples": samples, "events": [], "minute": None, "alert": None,
        }

    for batch_index in range(7):
        clock["now"] = BASE_MS + batch_index * 1000 + 980
        for side in ("L", "R"):
            response = client.post(
                "/api/v1/ingest/batch", json=payload(side, batch_index),
                headers={"X-Device-Key": keys[f"SL01-{side}"]},
            )
            assert response.status_code == 200 and response.json()["stored"] is True
    conn.rollback()
    assert conn.execute("SELECT count(*) AS n FROM fall_events WHERE elder_id = 9").fetchone()["n"] == 1
    conn.rollback()
    worker = login("worker1")
    events = client.get("/api/v1/fall-events?active=true", headers=worker)
    assert events.status_code == 200, events.text
    item = events.json()["items"][0]
    assert item["status"] == "awaiting_elder" and item["risk_level"] == "urgent"
    assert item["detected_at"] and item["impact_at"]
    assert "rapid_angular_change" in item["evidence"]["sequence"]
    for username in ("worker1", "elder1", "guardian1"):
        notifications = client.get("/api/v1/notifications", headers=login(username))
        assert notifications.status_code == 200
        assert notifications.json()["unread"] >= 1
