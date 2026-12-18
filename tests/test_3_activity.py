"""3단계 자동 시험: A~G 가상 일별 입력과 경계 사례.

계산값은 구현이 직접 구하고, 예상값은 이 테스트에만 둔다.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.activity import evaluate_activity

START = date(2026, 11, 19)
A_WEEK = [1250, 1350, 1450, 1550, 1650, 1750, 1850]
B_WEEK = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
A_INITIAL = A_WEEK * 4
B_INITIAL = B_WEEK * 4


def records_from(values, start=START):
    out = []
    for i, value in enumerate(values):
        d = (start + timedelta(days=i)).isoformat()
        if isinstance(value, dict):
            out.append({"date": d, **value})
        elif value is None:
            out.append({"date": d, "steps": None, "quality": "missing"})
        else:
            out.append({"date": d, "steps": value, "quality": "valid"})
    return out


def run(values, **kwargs):
    return evaluate_activity(records_from(values), **kwargs)


def day(result, index):
    return next(it for it in result["items"] if it["day_index"] == index)


def test_A_initial_28_days_then_1600_1550_is_normal():
    result = run(A_INITIAL + [1600, 1550])
    assert len(result["items"]) == 30
    assert result["activity_signals"] == []
    assert result["device_checks"] == []
    d29, d30 = day(result, 29), day(result, 30)
    assert d29["activity_status"] == "평소 범위"
    assert d30["activity_status"] == "평소 범위"
    assert d29["m"] == 1550
    assert d29["x"] == 1600
    assert d30["x"] == 1550
    assert d29["activity_signal"] is False and d30["activity_signal"] is False


def test_B_29th_1600_30th_1550_S_and_rate_and_one_confirmed_activity_signal():
    result = run(B_INITIAL + [1600, 1550])
    d29, d30 = day(result, 29), day(result, 30)
    assert d29["m"] == 4000
    assert d29["decrease_rate_pct"] == pytest.approx(60.0)
    assert d29["s"] == pytest.approx(5.39, abs=0.01)
    assert d29["activity_status"] == "하락 관찰"
    assert d29["activity_signal"] is False  # 첫날은 관찰만
    assert d30["decrease_rate_pct"] == pytest.approx(61.25)
    assert d30["s"] == pytest.approx(10.91, abs=0.01)
    assert d30["z"] == pytest.approx(-4.13, abs=0.01)
    assert d30["activity_status"] == "안부 확인"
    assert d30["activity_signal"] is True
    assert set(d30["signal_rules"]) == {"rapid_drop", "cumulative_decline"}
    assert result["activity_signals"] == ["2026-12-18"]  # 한 건으로 확인
    assert result["device_checks"] == []


def test_C_three_nulls_first_day_no_case_second_day_one_device_check_third_no_duplicate():
    result = run(B_INITIAL + [None, None, None])
    assert result["activity_signals"] == []
    assert result["device_checks"] == ["2026-12-18"]
    d29, d30, d31 = day(result, 29), day(result, 30), day(result, 31)
    assert d29["activity_status"] == "판정 보류" and d29["device_check"] is False
    assert "데이터 없음" in d29["reason"]
    assert d30["activity_status"] == "판정 보류" and d30["device_check"] is True
    assert "기기 확인" in d30["reason"]
    assert d31["activity_status"] == "판정 보류" and d31["device_check"] is True
    assert d31["device_check_new"] is False
    assert d31["missing_streak"] == 3
    assert "기기 확인" in d31["reason"]


def test_D_3600_3450_3000_3150_fourth_day_S_4_14_cumulative_only():
    result = run(B_INITIAL + [3600, 3450, 3300, 3150])
    alerts = result["activity_signals"]
    assert alerts == ["2026-12-20"]
    d32 = day(result, 32)
    assert d32["s"] == pytest.approx(4.14, abs=0.01)
    assert d32["signal_rules"] == ["cumulative_decline"]
    assert d32["activity_signal"] is True
    assert d32["activity_status"] == "안부 확인"
    for idx in (29, 30, 31):
        assert day(result, idx)["activity_signal"] is False


def test_E_1600_then_4000_recovers_without_alert():
    result = run(B_INITIAL + [1600, 4000])
    assert result["activity_signals"] == []
    d29, d30 = day(result, 29), day(result, 30)
    assert d29["activity_status"] == "하락 관찰"
    assert d30["activity_status"] == "평소 범위"
    assert d30["x"] == 4000
    assert d30["s"] == 0.0
    assert d30["z_streak"] == 0 and d30["d_streak"] == 0
    assert "회복" in d30["reason"]
    # 미경보 구간의 보류값(1600)과 회복일(4000)을 기준선에 반영
    assert 1600 in result["final_state"]["baseline"]
    assert result["final_state"]["baseline"][-1] == 4000


def test_F_29th_1600_30th_missing_31st_1550_is_not_consecutive_decline():
    # 30일 행이 없는 입력: start_date/end_date로 31일까지 범위를 명시해 30일 결측을 채운다.
    records = records_from(B_INITIAL + [1600])
    records.append({"date": (START + timedelta(days=30)).isoformat(), "steps": 1550, "quality": "valid"})
    result = evaluate_activity(records, start_date=START, end_date=START + timedelta(days=30))
    assert result["activity_signals"] == []
    d29, d30, d31 = day(result, 29), day(result, 30), day(result, 31)
    assert d29["activity_status"] == "하락 관찰"
    assert d30["x"] is None and d30["activity_status"] == "판정 보류"
    assert d31["x"] == 1550
    assert d31["activity_status"] == "하락 관찰"
    assert d31["activity_signal"] is False
    assert d31["z_streak"] == 1 and d31["d_streak"] == 1
    assert result["device_checks"] == []  # 결측 1일뿐


def test_G_original_weekly_pattern_repeated_six_more_weeks_to_day70_has_zero_alerts():
    result = run(B_INITIAL + B_WEEK * 6)
    assert len(result["items"]) == 70
    assert result["activity_signals"] == []
    assert result["device_checks"] == []
    assert all(it["activity_signal"] is False for it in result["items"])


def test_real_zero_steps_is_valid_not_missing_and_can_signal():
    result = run(B_INITIAL + [0, 0])
    d29, d30 = day(result, 29), day(result, 30)
    assert d29["x"] == 0 and d29["steps"] == 0
    assert d29["observation_quality"] == "유효"
    assert d29["activity_status"] != "판정 보류"
    assert d30["decrease_rate_pct"] == pytest.approx(100.0)
    assert d30["activity_signal"] is True
    assert result["activity_signals"] == ["2026-12-18"]


def test_four_valid_days_is_forming_and_unjudged():
    result = run([1000, 1100, 1200, 1300])
    assert len(result["items"]) == 4
    for idx in range(1, 5):
        assert day(result, idx)["activity_status"] == "형성 중"
        assert day(result, idx)["activity_signal"] is False
        assert day(result, idx)["z"] is None and day(result, idx)["d"] is None
    # 4일 유효 뒤 5일째 결측: 활동 보류, 결측 1일(기기 확인 아님)
    result2 = run([1000, 1100, 1200, 1300, None])
    assert day(result2, 5)["activity_status"] == "판정 보류"
    assert day(result2, 5)["device_check"] is False
    assert result2["device_checks"] == []


def test_constant_baseline_mad_or_sigma_zero_holds_judgment_and_resets():
    result = run([500] * 28 + [100, 200])
    assert result["activity_signals"] == []
    d29, d30 = day(result, 29), day(result, 30)
    assert d29["activity_status"] == "판정 보류"
    assert "MAD 또는 σ=0" in d29["reason"]
    assert d29["s"] == 0.0 and d29["z_streak"] == 0 and d29["d_streak"] == 0
    assert d29["decrease_rate_pct"] == pytest.approx(80.0)
    assert d30["activity_status"] == "판정 보류"
    assert d29["x"] == 100 and d30["x"] == 200


def test_constant_zero_baseline_rate_is_null_and_no_alert():
    result = run([0] * 30)
    assert result["activity_signals"] == []
    assert all(it["x"] == 0 for it in result["items"])
    assert day(result, 29)["m"] == 0.0
    assert day(result, 29)["decrease_rate_pct"] is None
    assert day(result, 29)["activity_status"] == "판정 보류"


def test_duplicate_date_input_is_ignored_first_wins():
    records = records_from(B_INITIAL + [1600, 1550])
    dup = {
        "date": (START + timedelta(days=28)).isoformat(),
        "steps": 9999,
        "quality": "valid",
    }
    result = evaluate_activity(records + [dup])
    assert len(result["items"]) == 30
    assert day(result, 29)["x"] == 1600
    assert result["duplicates_ignored"] == [(START + timedelta(days=28)).isoformat()]
    assert day(result, 30)["activity_signal"] is True


def test_not_scheduled_day_breaks_continuity_but_is_not_device_missing():
    records = [
        {"date": (START + timedelta(days=0)).isoformat(), "steps": None, "quality": "missing"},
        {"date": (START + timedelta(days=1)).isoformat(), "scheduled": False, "quality": "not_scheduled", "steps": None},
        {"date": (START + timedelta(days=2)).isoformat(), "steps": None, "quality": "missing"},
    ]
    result = evaluate_activity(records)
    assert result["device_checks"] == []
    assert day(result, 2)["observation_quality"] == "관측 예정 아님"
    assert day(result, 2)["device_check"] is False
    assert day(result, 3)["missing_streak"] == 1
    assert day(result, 3)["device_check"] is False


def test_valid_day_resets_missing_streak_and_no_device_check_duplicate():
    result = run(B_INITIAL + [None, 4000, None, None, None])
    # 29 결측(1), 30 유효(초기화), 31 결측(1), 32 결측(2 -> 기기 확인 1건), 33 결측(추가 없음)
    assert result["device_checks"] == [
        (START + timedelta(days=31)).isoformat()
    ]
    assert day(result, 32)["device_check_new"] is True
    assert day(result, 33)["device_check_new"] is False


def test_recovery_after_alert_excludes_alert_segment_and_includes_recovery_day_once():
    result = run(B_INITIAL + [1600, 1550, 4000])
    assert result["activity_signals"] == ["2026-12-18"]
    d31 = day(result, 31)
    assert d31["activity_status"] == "평소 범위"
    assert d31["activity_signal"] is False
    assert d31["s"] == 0.0
    base = result["final_state"]["baseline"]
    assert 1600 not in base
    assert 1550 not in base
    assert base[-1] == 4000  # 회복일 1회 반영


def test_missing_after_alert_excludes_alert_segment_values():
    result = run(B_INITIAL + [1600, 1550, None])
    base = result["final_state"]["baseline"]
    assert 1600 not in base and 1550 not in base
    assert day(result, 31)["activity_status"] == "판정 보류"
    assert result["final_state"]["open_segment"] is False
    assert result["final_state"]["s"] == 0.0
