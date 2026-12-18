"""3A PMData 전처리·시간순 기준선 누수 방지·시나리오 구성 검증."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app import activity, baseline
from ml.experiments.pmdata.pmdata_common import MIN_OBSERVED_MINUTES, activity_records, load_participant_daily
from ml.experiments.pmdata.run_scenarios import alert_flags, build_scenario_records, choose_start_date


def test_daily_aggregation_distinguishes_actual_zero_missing_partial_and_conflict(tmp_path):
    rows = []
    # day1: 360 observed minutes (valid), 모두 실제 0 포함
    base1 = datetime(2020, 1, 1, 0, 0)
    for i in range(360):
        dt = base1 + timedelta(minutes=i)
        val = 0 if i < 100 else 2
        rows.append({"dateTime": dt.strftime("%Y-%m-%d %H:%M:%S"), "value": str(val)})
    # day2: 100 observed minutes only -> insufficient
    base2 = datetime(2020, 1, 2, 0, 0)
    for i in range(100):
        rows.append({"dateTime": (base2 + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"), "value": "3"})
    # day3: 360 observed minutes but duplicate conflict at one minute -> excluded, not arbitrary chosen
    base3 = datetime(2020, 1, 3, 0, 0)
    for i in range(360):
        rows.append({"dateTime": (base3 + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"), "value": "4"})
    rows.append({"dateTime": "2020-01-03 01:00:00", "value": "99"})
    # day5: 360 observed minutes valid; day4 has no rows -> missing
    base5 = datetime(2020, 1, 5, 0, 0)
    for i in range(360):
        rows.append({"dateTime": (base5 + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"), "value": "5"})
    p = tmp_path / "steps.json"
    p.write_text(json.dumps(rows), encoding="utf-8")
    daily, meta = load_participant_daily("p_test", p)
    d1 = daily[daily.date == date(2020, 1, 1)].iloc[0]
    d2 = daily[daily.date == date(2020, 1, 2)].iloc[0]
    d3 = daily[daily.date == date(2020, 1, 3)].iloc[0]
    d4 = daily[daily.date == date(2020, 1, 4)].iloc[0]
    d5 = daily[daily.date == date(2020, 1, 5)].iloc[0]
    assert d1["quality"] == "valid" and d1["steps"] == (260 * 2) and d1["actual_zero_minutes"] == 100
    assert d1["observed_minutes"] == 360 and d1["missing_minutes"] == 1080
    assert d2["quality"] == "insufficient" and pd.isna(d2["steps"]) and d2["observed_minutes"] == 100
    assert d3["quality"] == "insufficient" and d3["duplicate_conflict"] and pd.isna(d3["steps"])
    assert d4["quality"] == "missing" and pd.isna(d4["steps"]) and d4["observed_minutes"] == 0
    assert d5["quality"] == "valid" and d5["steps"] == 1800
    assert meta["conflicting_duplicate_times"] == 1 and meta["conflict_dates"] == ["2020-01-03"]
    # 실제 0은 결측으로 바꾸지 않음
    recs = activity_records(daily)
    r1 = next(r for r in recs if r["date"] == "2020-01-01")
    r4 = next(r for r in recs if r["date"] == "2020-01-04")
    assert r1["quality"] == "valid" and r1["steps"] == 520
    assert r4["quality"] == "missing" and r4["steps"] is None


def test_baseline_is_chronological_without_future_leakage():
    start = date(2020, 1, 1)
    records = []
    for i in range(55):
        d = (start + timedelta(days=i)).isoformat()
        records.append({"date": d, "steps": 1000 + i * 10, "quality": "valid"})
    cut = 40
    full = baseline.evaluate_personal_baseline(records, start_date=records[0]["date"], end_date=records[-1]["date"], final_through=records[-1]["date"], source_kind="pmdata")
    prefix = baseline.evaluate_personal_baseline(records[:cut], start_date=records[0]["date"], end_date=records[cut - 1]["date"], final_through=records[cut - 1]["date"], source_kind="pmdata")
    full_items = {it["date"]: it for it in full["items"]}
    for item in prefix["items"]:
        other = full_items[item["date"]]
        for key in ("steps", "m", "x", "decrease_rate_pct", "z", "d", "s", "z_streak", "d_streak", "activity_status", "activity_signal", "signal_rules"):
            assert item[key] == other[key], key
    # 미래 값을 크게 바꿔도 과거 기준선이 변하지 않음
    future_changed = [dict(r) for r in records]
    for i in range(cut, len(future_changed)):
        future_changed[i]["steps"] = 99999
    changed = baseline.evaluate_personal_baseline(future_changed, start_date=records[0]["date"], end_date=records[-1]["date"], final_through=records[-1]["date"], source_kind="pmdata")
    changed_items = {it["date"]: it for it in changed["items"]}
    for item in prefix["items"]:
        assert changed_items[item["date"]]["m"] == item["m"]
        assert changed_items[item["date"]]["s"] == item["s"]


def test_scenario_definitions_preserve_original_and_inject_only_change_window():
    start = date(2020, 2, 1)
    rows = []
    for i in range(40):
        rows.append({"date": start + timedelta(days=i), "valid_day": True, "observed_minutes": 1440, "missing_minutes": 0, "actual_zero_minutes": 0, "steps": 1000 + i * 10, "quality": "valid", "excluded_reason": None, "duplicate_conflict": False, "participant_id": "p_test", "observed_steps": 1000 + i * 10})
    g = pd.DataFrame(rows)
    chosen = choose_start_date(g)
    assert chosen is not None
    chosen_dt = chosen if isinstance(chosen, date) else chosen.date()
    assert (chosen_dt - start).days == 28
    scen = build_scenario_records(g, chosen)
    by_date = {r["date"]: r for r in scen["original_control"]}
    drop = {r["date"]: r for r in scen["drop_60pct_7d"]}
    for off in range(7):
        d = (chosen_dt + timedelta(days=off)).isoformat()
        assert drop[d]["steps"] == round(by_date[d]["steps"] * 0.40)
    d7 = (chosen_dt + timedelta(days=7)).isoformat()
    assert drop[d7]["steps"] == by_date[d7]["steps"]
    # 원본 control은 원본 steps 그대로
    for r in scen["original_control"]:
        orig = g[g["date"] == pd.Timestamp(r["date"]).date()].iloc[0]
        assert r["steps"] == int(orig["steps"])
    # 2일 연속 누락과 실제 0 구분
    miss = {r["date"]: r for r in scen["missing_two_days"]}
    for off in (0, 1):
        d = (chosen_dt + timedelta(days=off)).isoformat()
        assert miss[d]["quality"] == "missing" and miss[d]["steps"] is None
    zero = {r["date"]: r for r in scen["actual_zero_steps"]}
    d0 = chosen_dt.isoformat()
    assert zero[d0]["quality"] == "valid" and zero[d0]["steps"] == 0
    # 점진 감소는 7일간 단조 감소, day7 원본
    grad = {r["date"]: r for r in scen["gradual_60pct_7d"]}
    vals = [grad[(chosen_dt + timedelta(days=off)).isoformat()]["steps"] for off in range(7)]
    assert all(vals[i] >= vals[i + 1] for i in range(6))
    assert grad[d7]["steps"] == by_date[d7]["steps"]
    # 단독/결합 alert flag 분리
    assert alert_flags({"observation_quality": "유효", "z_streak": 2, "d_streak": 0, "s": 0, "activity_signal": True})["mad_z_only"] is True
    assert alert_flags({"observation_quality": "유효", "z_streak": 0, "d_streak": 2, "s": 4.1, "activity_signal": True})["cusum_only"] is True
    assert alert_flags({"observation_quality": "데이터 없음", "z_streak": 0, "d_streak": 0, "s": 0, "activity_signal": False})["combined"] is False


def test_pmdata_processed_summary_if_available():
    p = Path("ml/experiments/pmdata/processed/daily_steps.csv")
    if not p.is_file():
        pytest.skip("PMData processed daily file not built")
    df = pd.read_csv(p)
    assert df["participant_id"].nunique() == 16
    assert int(df["valid_day"].sum()) >= 1500
    assert MIN_OBSERVED_MINUTES == 360
    valid = df[df["valid_day"]]
    assert (valid["observed_minutes"] >= 360).all()
    assert (valid["duplicate_conflict"] == False).all()  # noqa: E712
