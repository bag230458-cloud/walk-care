"""B05 analysis tests: trend, profiles, daily metrics, scores, reference adapter, cleanup."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from datetime import timezone

import pytest

from app.analysis import gait, reference, service, trend
from app.analysis import config as analysis_config
from app.core.time import KST, now_kst
from app.ingest import jobs as ingest_jobs

WEEK = [3400, 3600, 3800, 4000, 4200, 4400, 4600]


def _base_days(count: int = 28, start: date = date(2026, 1, 1)) -> list[tuple[date, int]]:
    return [(start + timedelta(days=i), WEEK[i % 7]) for i in range(count)]


def _days_with(extra: list[int]) -> list[tuple[date, int]]:
    base = _base_days()
    start = base[-1][0] + timedelta(days=1)
    return base + [(start + timedelta(days=i), value) for i, value in enumerate(extra)]


@pytest.mark.parametrize(
    "extra,expected",
    [
        ([], "stable"),
        ([1900], "stable"),
        ([1900, 1850], "sudden_drop"),
        ([1900, 1850] + [1500] * 12, "sudden_drop"),
        ([1900, 4000], "stable"),
        ([1900, 1850, 4100, 4200], "stable"),
    ],
)
def test_trend_mad_rules(extra, expected):
    result = trend.judge(_days_with(extra))
    assert result["trend"] == expected
    if expected == "sudden_drop":
        assert result["change_date"] == date(2026, 1, 29)
        assert result["baseline"] == pytest.approx(4000)
        assert result["mad"] == pytest.approx(400)


def test_trend_gradual_decline_and_forming():
    gradual = [4000, 4200, 3800, 4100, 3900, 4300, 3700] * 2 + [
        round(4000 * (0.96 ** i)) for i in range(1, 15)
    ]
    result = trend.judge(_days_with(gradual))
    assert result["trend"] == "gradual_decline"
    assert result["change_date"] is not None
    assert result["cusum"] is not None and result["cusum"] > 4
    forming = trend.judge(_base_days(4))
    assert forming["trend"] == "forming" and forming["baseline"] is None


def test_gait_profile_fit_and_deviation_judgment():
    windows = []
    for i in range(20):
        windows.append({
            "L.stride_ms": 1100 + (i % 3 - 1) * 10, "R.stride_ms": 1110 + (i % 3 - 1) * 10,
            "L.stride_cv_pct": 3.0, "R.stride_cv_pct": 3.2,
            "L.stance_ms": 650.0, "R.stance_ms": 640.0,
            "L.heel_to_ball_ms": 150.0, "R.heel_to_ball_ms": 145.0,
            "LR.stance_diff_pct": 5.0,
        })
    profile = gait.fit(windows, window_s=10, version="test-v1", stand={})
    assert set(profile["sides"]) == {"L", "R"}
    assert "L.stride_ms" in profile["features"] and "LR.stance_diff_pct" in profile["features"]
    assert profile["features"]["L.stride_ms"]["median"] == pytest.approx(1100.0)
    normal = gait.judge_deviation(profile, windows[-1], windows[-1])
    assert normal["status"] == "normal"
    assert normal["reason"] is None
    assert normal["profile_version"] == "test-v1"
    slow = {key: value for key, value in windows[-1].items()}
    for side in ("L", "R"):
        slow[f"{side}.stride_ms"] = 1700.0
        slow[f"{side}.stance_ms"] = 900.0
    changed = gait.judge_deviation(profile, slow, slow)
    assert changed["status"] == "changed"
    out_keys = {row["key"] for row in changed["features"] if row["out"]}
    assert {"stride", "stance"} <= out_keys
    few = gait.judge_deviation(profile, {"L.stride_ms": 1700.0, "R.stride_ms": 1700.0}, None)
    assert few["status"] == "unknown" and few["reason"] == "few_steps"


def test_profile_fit_requires_minimum_windows():
    one = {"L.stride_ms": 1000.0, "R.stride_ms": 1000.0}
    with pytest.raises(ValueError):
        gait.fit([one] * 3, window_s=10, version="too-few")


def test_train_profile_10_and_30_seconds_from_step_cycles(conn):
    start = datetime.now(timezone.utc) - timedelta(seconds=240)
    rows = []
    for side in ("L", "R"):
        for i in range(180):
            heel = start + timedelta(seconds=i)
            rows.append((
                9, side, "slipper", heel, heel.timestamp() + 0.6, heel.timestamp() + 0.12,
                600, 1000, 120, 1500, 1200,
            ))
    for row in rows:
        conn.execute(
            "INSERT INTO step_cycles(elder_id, side, source, heel_at, ball_at, toe_off_at, "
            "stance_ms, stride_ms, heel_to_ball_ms, peak_heel, peak_ball) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (elder_id, side, source, heel_at) DO NOTHING",
            (
                9, row[1], row[2], row[3],
                start + (row[3] - start) + timedelta(milliseconds=120),
                start + (row[3] - start) + timedelta(milliseconds=600),
                *row[6:],
            ),
        )
    conn.commit()
    profile10 = service.train_profile(conn, 9, source="slipper", window_s=10, version="p10")
    profile30 = service.train_profile(conn, 9, source="slipper", window_s=30, version="p30")
    assert profile10["window_s"] == 10 and profile10["n_windows"] >= 20
    assert profile30["window_s"] == 30 and profile30["n_windows"] >= 8
    assert profile10["features"]["L.stride_ms"]["median"] == pytest.approx(1000.0)
    assert profile30["features"]["LR.stance_diff_pct"]["median"] == pytest.approx(0.0)
    conn.rollback()


def test_score_expected_virtual_drop_76_watch():
    days: list[dict] = []
    start = date(2026, 12, 1)
    for i, value in enumerate(WEEK * 4):
        days.append({
            "date": start + timedelta(days=i), "steps": value, "valid": True,
            "gait_changed": False,
            "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118,
        })
    for i, value in enumerate([1900, 1850]):
        days.append({
            "date": start + timedelta(days=28 + i), "steps": value, "valid": True,
            "gait_changed": False,
            "stance_diff_pct": 4.8, "stride_cv_pct": 3.9, "heel_to_ball_ms": 130,
        })
    trend_result = trend.judge([(d["date"], d["steps"]) for d in days])
    assert trend_result["trend"] == "sudden_drop"
    elder = {"region_code": "11140", "virtual_history": [{"name": "급식·돌봄 지원", "status": "unknown"}]}
    values = service._score_values(trend_result, days, elder, [])
    assert values["trend"] == "sudden_drop"
    assert values["score"] is None
    assert values["level"] is None
    assert values["score_confirmed"] is False
    assert values["score_range"] == {"min": 61, "max": 76}
    assert values["level_range"] == {"min": "watch", "max": "watch"}
    components = {c["key"]: c for c in values["components"]}
    assert (components["activity"]["min_points"], components["activity"]["max_points"]) == (35, 35)
    assert (components["stability"]["min_points"], components["stability"]["max_points"]) == (11, 11)
    assert (components["welfare_gap"]["min_points"], components["welfare_gap"]["max_points"]) == (15, 30)
    assert components["welfare_gap"]["points"] is None
    assert components["welfare_gap"]["confirmed"] is False
    assert (components["environment"]["min_points"], components["environment"]["max_points"]) == (0, 0)
    assert "welfare_gap" in values["missing"]
    assert "stride_length" in values["missing"]

    confirmed_elder = {"region_code": "11140", "virtual_history": []}
    confirmed = service._score_values(trend_result, days, confirmed_elder, [])
    assert confirmed["score"] == 76
    assert confirmed["level"] == "watch"
    assert confirmed["score_confirmed"] is True
    assert confirmed["score_range"] == {"min": 76, "max": 76}
    assert [c["points"] for c in confirmed["components"]] == [35, 11, 30, 0]
    assert confirmed["score"] == sum(c["points"] for c in confirmed["components"])
    assert "welfare_gap" not in confirmed["missing"]
    assert "stride_length" in confirmed["missing"]


def _add_minutes(conn, elder_id, day, source, *, sides=("L", "R"), count=60, steps=10):
    start = datetime.combine(day, time(0, 0), tzinfo=KST)
    for side in sides:
        for i in range(count):
            minute = start + timedelta(minutes=i)
            conn.execute(
                "INSERT INTO minute_stats(elder_id, minute, side, source, steps, still_s, worn) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (elder_id, minute, side, source) DO UPDATE SET "
                "steps=EXCLUDED.steps, still_s=EXCLUDED.still_s, worn=EXCLUDED.worn",
                (elder_id, minute, side, source, steps, 0, True),
            )
    conn.commit()


def test_daily_hourly_api_recompute_and_missing_day(client, conn, login):
    headers = login("worker1")
    day = now_kst().date() - timedelta(days=1)
    _add_minutes(conn, 9, day, "slipper", sides=("L", "R"), count=60, steps=10)
    service.recompute(conn, 9, day, "slipper")
    conn.commit()
    daily = client.get(f"/api/v1/elders/9/metrics/daily?from={day.isoformat()}&to={day.isoformat()}", headers=headers)
    assert daily.status_code == 200, daily.text
    body = daily.json()
    item = body["items"][0]
    assert item["date"] == day.isoformat()
    assert item["valid"] is True
    assert item["steps"] == 1200
    assert item["wear_min"] == 60
    assert item["stride_length"] is None
    assert item["missing_reason"]["stride_length"] == "unverified"
    assert body["baseline"]["status"] == "forming"
    missing_day = day - timedelta(days=2)
    daily2 = client.get(f"/api/v1/elders/9/metrics/daily?from={missing_day.isoformat()}&to={missing_day.isoformat()}", headers=headers).json()
    assert daily2["items"][0]["valid"] is False
    assert daily2["items"][0]["steps"] is None
    assert daily2["items"][0]["missing_reason"]["all"] == "no_data"
    hourly = client.get(f"/api/v1/elders/9/metrics/hourly?date={day.isoformat()}", headers=headers)
    assert hourly.status_code == 200
    hours = hourly.json()["items"]
    assert len(hours) == 24
    assert sum(h["steps"] or 0 for h in hours) == 1200


def test_daily_one_side_and_short_wear_are_not_valid(client, conn, login):
    headers = login("worker1")
    day = now_kst().date() - timedelta(days=1)
    _add_minutes(conn, 9, day, "slipper", sides=("L",), count=30, steps=5)
    service.recompute(conn, 9, day, "slipper")
    conn.commit()
    item = client.get(f"/api/v1/elders/9/metrics/daily?from={day.isoformat()}&to={day.isoformat()}", headers=headers).json()["items"][0]
    assert item["valid"] is False
    assert item["missing_reason"]["steps"] == "one_side"
    assert item["missing_reason"]["wear_min"] == "insufficient_wear"
    assert item["stance_diff_pct"] is None
    assert item["missing_reason"]["stance_diff_pct"] == "one_side"


def test_profile_put_get_roles_and_conflict(client, conn, login):
    admin = login("admin1")
    worker = login("worker1")
    guardian = login("guardian1")
    payload = {
        "version": "demo-v1", "window_s": 10, "sides": ["L", "R"], "stand": {},
        "features": {"L.stride_ms": {"median": 1000, "mad": 50, "floor": 20}},
        "n_windows": 20, "recorded_at": "2026-12-19T05:00:00+09:00",
    }
    assert client.get("/api/v1/elders/9/gait-profile?window_s=10", headers=worker).status_code == 404
    assert client.put("/api/v1/elders/9/gait-profile", json=payload, headers=worker).status_code == 403
    assert client.put("/api/v1/elders/9/gait-profile", json=payload, headers=guardian).status_code == 403
    created = client.put("/api/v1/elders/9/gait-profile", json=payload, headers=admin)
    assert created.status_code == 200, created.text
    assert created.json()["version"] == "demo-v1"
    assert client.put("/api/v1/elders/9/gait-profile", json=payload, headers=admin).status_code == 409
    fetched = client.get("/api/v1/elders/9/gait-profile?window_s=10", headers=worker)
    assert fetched.status_code == 200 and fetched.json()["features"]["L.stride_ms"]["median"] == 1000
    assert client.get("/api/v1/elders/9/gait-profile?window_s=10", headers=guardian).status_code == 403


def test_live_deviation_changes_with_profile_and_two_windows(client, conn, login):
    admin = login("admin1")
    worker = login("worker1")
    features = {}
    for side in ("L", "R"):
        features[f"{side}.stride_ms"] = {"median": 1000, "mad": 30, "floor": 20}
        features[f"{side}.stance_ms"] = {"median": 600, "mad": 30, "floor": 20}
    payload = {
        "version": "live-v1", "window_s": 10, "sides": ["L", "R"], "stand": {},
        "features": features, "n_windows": 20, "recorded_at": "2026-12-19T05:00:00+09:00",
    }
    assert client.put("/api/v1/elders/9/gait-profile", json=payload, headers=admin).status_code == 200
    now = now_kst()
    for side in ("L", "R"):
        for i in range(16):
            heel = now - timedelta(seconds=18) + timedelta(seconds=i)
            conn.execute(
                "INSERT INTO step_cycles(elder_id, side, source, heel_at, stance_ms, stride_ms, heel_to_ball_ms) "
                "VALUES (9, %s, 'slipper', %s, 900, 1700, 120)",
                (side, heel),
            )
    conn.commit()
    deviation = service.live_deviation(conn, 9, "slipper")
    assert deviation is not None
    assert deviation["status"] == "changed"
    assert deviation["profile_version"] == "live-v1"
    assert deviation["window_s"] == 10
    out_keys = {f["key"] for f in deviation["features"] if f["out"]}
    assert "stride" in out_keys and "stance" in out_keys
    conn.rollback()


def test_unprocessed_raw_batches_are_not_deleted(conn):
    conn.execute(
        "INSERT INTO gait_batches(device_id, boot, seq, t0_ms, clock, hz, samples, events, received_at, processed_at) "
        "VALUES ('SL01-L', 9001, 1, 0, 'ntp', 50, '[]'::jsonb, '[]'::jsonb, now() - interval '8 hours', NULL)"
    )
    conn.execute(
        "INSERT INTO gait_batches(device_id, boot, seq, t0_ms, clock, hz, samples, events, received_at, processed_at) "
        "VALUES ('SL01-L', 9001, 2, 0, 'ntp', 50, '[]'::jsonb, '[]'::jsonb, now() - interval '8 hours', now() - interval '7 hours')"
    )
    conn.commit()
    deleted = ingest_jobs.cleanup_old_batches(conn)
    conn.commit()
    assert deleted == 1
    row = conn.execute("SELECT seq FROM gait_batches WHERE boot = 9001").fetchall()
    conn.rollback()
    assert row == [{"seq": 1}]


def test_reference_window_contract_units_and_gap_rejection():
    rows = [
        {"t_ms": 1_800_000_000_000 + i * 20, "ax": 4096, "ay": 0, "az": 0, "gx": 65.5, "gy": 0, "gz": 0}
        for i in range(100)
    ]
    array, reason, ts = reference._reference_window(rows)
    assert reason is None and ts is not None
    assert array is not None and array.shape == (6, 100)
    assert array[0, 0] == pytest.approx(9.80665, rel=1e-5)
    assert array[3, 0] == pytest.approx(3.141592653589793 / 180.0, rel=1e-4)
    too_few, reason_few, _ = reference._reference_window(rows[:50])
    assert too_few is None and reason_few.startswith("insufficient_samples")
    gapped = [dict(row) for row in rows]
    for i in range(50, 100):
        gapped[i]["t_ms"] += 1000
    gap_array, gap_reason, _ = reference._reference_window(gapped)
    assert gap_array is None and gap_reason == "noncontiguous_or_gapped_window"
    missing_imu = [dict(row) for row in rows]
    missing_imu[10]["ax"] = None
    miss_array, miss_reason, _ = reference._reference_window(missing_imu)
    assert miss_array is None and miss_reason == "imu_missing_in_window"


def test_reference_worker_is_reference_only_when_runtime_available():
    if not reference._worker_python().is_file() or not reference.DUAL_MODEL.is_file():
        pytest.skip("local reference onnx runtime/model not available")
    result = reference._run_worker(reference.DUAL_MODEL, "dual", __import__("numpy").zeros((12, 100), dtype="float32"))
    if "error" in result:
        pytest.skip(f"reference runtime unavailable: {result['error']}")
    assert set(result["probabilities"]) == {"standing", "walking"}
    assert result["probabilities"]["standing"] + result["probabilities"]["walking"] == pytest.approx(1.0, abs=1e-5)


def test_not_worn_or_stopped_sensor_is_not_counted_as_activity_decline(client, conn, login):
    headers = login("worker1")
    day = now_kst().date() - timedelta(days=1)
    start = datetime.combine(day, time(0, 0), tzinfo=KST)
    for side in ("L", "R"):
        for i in range(30):
            conn.execute(
                "INSERT INTO minute_stats(elder_id, minute, side, source, steps, still_s, worn) "
                "VALUES (9, %s, %s, 'slipper', 5, 0, false)",
                (start + timedelta(minutes=i), side),
            )
    conn.commit()
    service.recompute(conn, 9, day, "slipper")
    conn.commit()
    item = client.get(
        f"/api/v1/elders/9/metrics/daily?from={day.isoformat()}&to={day.isoformat()}", headers=headers
    ).json()["items"][0]
    assert item["valid"] is False
    assert item["wear_min"] == 0
    assert item["missing_reason"]["wear_min"] == "insufficient_wear"
    score = client.get("/api/v1/elders/9/score", headers=headers).json()
    assert score["trend"] == "forming"
    assert score["score"] is None
    assert score["score_range"] is None
