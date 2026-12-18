"""PMData 원본 vs 인위적 활동 감소 시나리오에서 MAD/CUSUM/결합 탐지 성능 비교."""
from __future__ import annotations

import copy
import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import activity
from ml.experiments.pmdata.pmdata_common import (
    BASELINE_DAYS, FOLLOWUP_DAYS, MIN_PRIOR_VALID_FOR_SCENARIO, RESULTS_DIR,
    activity_records, load_processed_daily,
)

THRESHOLD_MAX_DELAY = 7
ALGORITHMS = ("mad_z_only", "cusum_only", "combined")


def choose_start_date(g: pd.DataFrame) -> pd.Timestamp | None:
    g = g.sort_values("date").reset_index(drop=True)
    valid = g["valid_day"].to_numpy(bool)
    for i in range(len(g)):
        if i + FOLLOWUP_DAYS <= len(g) and int(valid[:i].sum()) >= MIN_PRIOR_VALID_FOR_SCENARIO and bool(valid[i : i + 7].all()):
            return g.loc[i, "date"]
    return None


def alert_flags(item: dict) -> dict[str, bool]:
    valid = item.get("observation_quality") == "유효"
    return {
        "mad_z_only": bool(valid and int(item.get("z_streak") or 0) >= 2),
        "cusum_only": bool(valid and int(item.get("d_streak") or 0) >= 2 and float(item.get("s") or 0.0) > 4.0),
        "combined": bool(item.get("activity_signal")),
    }


def build_scenario_records(g: pd.DataFrame, start: pd.Timestamp) -> dict[str, list[dict]]:
    g = g.sort_values("date").reset_index(drop=True)
    dates = list(g["date"])
    start_idx = dates.index(start)
    window_dates = dates[start_idx : start_idx + FOLLOWUP_DAYS]
    base_daily = g.iloc[: start_idx + FOLLOWUP_DAYS].copy().reset_index(drop=True)
    scenarios = {}

    def apply_mod(modifier):
        d = base_daily.copy()
        for off, dt in enumerate(window_dates):
            mask = d["date"] == dt
            idx = d.index[mask][0]
            orig = d.at[idx, "steps"]
            orig_float = float(orig) if not pd.isna(orig) else None
            mod = modifier(off, orig_float, d.loc[idx])
            if mod is None:
                continue
            d.at[idx, "steps"] = mod.get("steps", d.at[idx, "steps"])
            d.at[idx, "quality"] = mod.get("quality", d.at[idx, "quality"])
            d.at[idx, "valid_day"] = mod.get("valid_day", d.at[idx, "valid_day"])
        return activity_records(d)

    scenarios["original_control"] = activity_records(base_daily)
    for rate in (0.20, 0.40, 0.60, 0.80):
        key = f"drop_{int(rate*100)}pct_7d"
        scenarios[key] = apply_mod(lambda off, orig, row, r=rate: {"steps": int(round(orig * (1 - r))), "quality": "valid", "valid_day": True} if (off < 7 and orig is not None) else None)
    scenarios["gradual_60pct_7d"] = apply_mod(lambda off, orig, row: {"steps": int(round(orig * (1 - 0.60 * (off + 1) / 7.0))), "quality": "valid", "valid_day": True} if (off < 7 and orig is not None) else None)
    scenarios["one_day_drop_60pct_recovery"] = apply_mod(lambda off, orig, row: {"steps": int(round(orig * 0.40)), "quality": "valid", "valid_day": True} if (off == 0 and orig is not None) else None)
    scenarios["missing_two_days"] = apply_mod(lambda off, orig, row: {"steps": None, "quality": "missing", "valid_day": False} if off < 2 else None)
    scenarios["actual_zero_steps"] = apply_mod(lambda off, orig, row: {"steps": 0, "quality": "valid", "valid_day": True} if off == 0 else None)
    return scenarios


def run_participant(g: pd.DataFrame, pid: str) -> tuple[list[dict], list[dict], list[dict], dict | None]:
    start = choose_start_date(g)
    if start is None:
        return [], [], [], {"participant_id": pid, "eligible": False, "reason": "insufficient_prior_valid_days_or_no_7day_valid_window"}
    g = g.sort_values("date").reset_index(drop=True)
    dates = list(g["date"])
    start_idx = dates.index(start)
    end_date = dates[start_idx + FOLLOWUP_DAYS - 1]
    scenarios = build_scenario_records(g, start)
    start_iso = start.isoformat()
    eval_items = {}
    case_rows, detail_rows = [], []
    for sc_name, records in scenarios.items():
        result = activity.evaluate_activity(records, start_date=str(dates[0]), end_date=str(end_date), final_through=str(end_date))
        items = {it["date"]: it for it in result["items"]}
        eval_items[sc_name] = items
        for off in range(FOLLOWUP_DAYS):
            dt = (start + timedelta(days=off)).isoformat()
            it = items.get(dt)
            if it is None:
                continue
            detail_rows.append({
                "participant_id": pid, "scenario": sc_name, "date": dt, "day_offset": off,
                "steps": it.get("steps"), "observation_quality": it.get("observation_quality"),
                "m": it.get("m"), "decrease_rate_pct": it.get("decrease_rate_pct"), "z": it.get("z"), "d": it.get("d"), "s": it.get("s"),
                "z_streak": it.get("z_streak"), "d_streak": it.get("d_streak"), "activity_status": it.get("activity_status"),
                "activity_signal": bool(it.get("activity_signal")), "signal_rules": "|".join(it.get("signal_rules") or []),
                "device_check": bool(it.get("device_check")), "missing_streak": it.get("missing_streak"), "reason": it.get("reason"),
            })
    # control alerts per algorithm in same window
    control_dates = [(start + timedelta(days=off)).isoformat() for off in range(FOLLOWUP_DAYS)]
    control_alerts = {alg: any(alert_flags(eval_items["original_control"].get(d, {}))[alg] for d in control_dates if d in eval_items["original_control"]) for alg in ALGORITHMS}
    changed_offsets = {
        "original_control": list(range(FOLLOWUP_DAYS)),
        "drop_20pct_7d": list(range(7)), "drop_40pct_7d": list(range(7)), "drop_60pct_7d": list(range(7)), "drop_80pct_7d": list(range(7)),
        "gradual_60pct_7d": list(range(7)),
        "one_day_drop_60pct_recovery": [0],
        "missing_two_days": [0, 1],
        "actual_zero_steps": [0],
    }
    for sc_name, iter_items in eval_items.items():
        for alg in ALGORITHMS:
            delays = []
            for off in range(FOLLOWUP_DAYS):
                dt = (start + timedelta(days=off)).isoformat()
                it = iter_items.get(dt)
                if it is not None and alert_flags(it)[alg]:
                    delays.append(off)
            delay = delays[0] if delays else None
            detected = delay is not None
            within7 = bool(detected and delay <= THRESHOLD_MAX_DELAY)
            alert_on_changed = any(
                off in changed_offsets.get(sc_name, [])
                and alert_flags(iter_items.get((start + timedelta(days=off)).isoformat(), {}))[alg]
                for off in range(FOLLOWUP_DAYS)
            )
            case_rows.append({
                "participant_id": pid, "scenario": sc_name, "algorithm": alg, "start_date": start_iso,
                "detected": detected, "detected_within_7d": within7, "delay_days": delay,
                "first_alert_date": (start + timedelta(days=delay)).isoformat() if delay is not None else None,
                "original_control_alert_in_window": control_alerts[alg],
                "detected_when_control_clean": bool(detected and not control_alerts[alg]),
                "alert_on_changed_period": bool(alert_on_changed),
                "device_check_in_window": any(bool((iter_items.get((start + timedelta(days=off)).isoformat()) or {}).get("device_check")) for off in range(FOLLOWUP_DAYS)),
                "actual_zero_quality_valid_day0": (iter_items.get(start_iso) or {}).get("observation_quality") == "유효" and (iter_items.get(start_iso) or {}).get("steps") == 0 if sc_name == "actual_zero_steps" else None,
            })
    meta = {"participant_id": pid, "eligible": True, "start_date": start_iso, "end_date": end_date.isoformat(), "prior_valid_days": int(g.loc[: start_idx - 1, "valid_day"].sum()), "baseline_days_config": BASELINE_DAYS}
    return case_rows, detail_rows, [], meta


def summarize(case_df: pd.DataFrame, control_cases: pd.DataFrame | None = None) -> list[dict]:
    rows = []
    for (sc, alg), group in case_df.groupby(["scenario", "algorithm"], sort=False):
        delays = group.loc[group["detected"], "delay_days"].astype(float)
        rows.append({
            "scenario": sc, "algorithm": alg, "n": int(len(group)),
            "detected": int(group["detected"].sum()), "detection_rate": float(group["detected"].mean()),
            "detected_within_7d": int(group["detected_within_7d"].sum()), "within_7d_rate": float(group["detected_within_7d"].mean()),
            "missed": int((~group["detected"]).sum()),
            "mean_delay_days_detected": float(delays.mean()) if len(delays) else None,
            "median_delay_days_detected": float(delays.median()) if len(delays) else None,
            "delay_days_values": sorted(int(x) for x in delays.tolist()),
            "original_control_alert_cases": int(group["original_control_alert_in_window"].sum()),
            "detected_when_control_clean": int(group["detected_when_control_clean"].sum()),
            "control_clean_detection_rate": float(group.loc[~group["original_control_alert_in_window"], "detected"].mean()) if (~group["original_control_alert_in_window"]).any() else None,
            "alert_on_changed_period_count": int(group["alert_on_changed_period"].sum()),
            "alert_on_changed_period_rate": float(group["alert_on_changed_period"].mean()),
            "device_check_in_window": int(group["device_check_in_window"].sum()),
        })
    return rows


def main() -> int:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    daily = load_processed_daily()
    all_cases, all_details, metas = [], [], []
    for pid, g in daily.groupby("participant_id"):
        cases, details, _, meta = run_participant(g, pid)
        all_cases.extend(cases); all_details.extend(details)
        if meta:
            metas.append(meta)
    case_df = pd.DataFrame(all_cases)
    detail_df = pd.DataFrame(all_details)
    case_df.to_csv(RESULTS_DIR / "scenario_case_results.csv", index=False)
    detail_df.to_csv(RESULTS_DIR / "scenario_daily_details.csv", index=False)
    (RESULTS_DIR / "scenario_participants.json").write_text(json.dumps(metas, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = summarize(case_df)
    summary_df = pd.DataFrame(summary)
    summary_df.to_csv(RESULTS_DIR / "algorithm_performance_summary.csv", index=False)
    # 참여자별 탐지 성능
    per_participant = []
    for (sc, alg, pid), group in case_df.groupby(["scenario", "algorithm", "participant_id"]):
        delays = group.loc[group["detected"], "delay_days"].astype(float)
        per_participant.append({"scenario": sc, "algorithm": alg, "participant_id": pid, "detected": bool(group["detected"].iloc[0]), "detected_within_7d": bool(group["detected_within_7d"].iloc[0]), "delay_days": int(delays.iloc[0]) if len(delays) else None, "original_control_alert_in_window": bool(group["original_control_alert_in_window"].iloc[0])})
    pd.DataFrame(per_participant).to_csv(RESULTS_DIR / "per_participant_detection.csv", index=False)
    # 시나리오 정의/설명 JSON
    payload = {
        "dataset": "PMData Fitbit steps.json (CC BY 4.0, https://osf.io/vx4bk/, https://datasets.simula.no/pmdata/)",
        "source_vs_injected": "원본 PMData 일별 관측과 인위적 감소·누락·0걸음 주입 실험 데이터를 분리하였다. 원본에는 복지 위기 정답 라벨이 없다.",
        "validity_criterion": "observed_minutes >= 360 and no conflicting duplicate minute values; actual 0 preserved; missing minutes not filled; analysis criterion, not official/clinical.",
        "baseline_rule": "기존 app/activity.py의 시간순 MAD/CUSUM(직전 최대 28 유효일, 5일 미만 형성 중, MAD/σ=0 보류, 동결/회복 규칙) 변경 없음",
        "algorithms": {"mad_z_only": "기존 z_streak>=2 (Z<=-3.5 2일 연속)만 사용", "cusum_only": "기존 d_streak>=2 and S>4만 사용", "combined": "기존 activity_signal(MAD+CUSUM 결합)"},
        "scenario_definitions": {
            "original_control": "원본 활동량 유지(동일 시작일·8일 관찰)",
            "drop_20pct_7d": "원본 steps×0.80을 7일간 유지",
            "drop_40pct_7d": "원본 steps×0.60을 7일간 유지",
            "drop_60pct_7d": "원본 steps×0.40을 7일간 유지",
            "drop_80pct_7d": "원본 steps×0.20을 7일간 유지",
            "gradual_60pct_7d": "7일간 원본 대비 감소율 60%×(day+1)/7 (day0 8.57% → day6 60%), day7 원본",
            "one_day_drop_60pct_recovery": "day0만 원본×0.40, day1부터 원본",
            "missing_two_days": "day0·day1 quality=missing(steps=None), day2부터 원본",
            "actual_zero_steps": "day0 유효 관측 steps=0, day1부터 원본",
        },
        "followup_days": FOLLOWUP_DAYS,
        "detection_delay_definition": "변화 발생일=day0(지연 0일). 7일 이내 탐지=day0부터 day7까지(지연 0~7일) 첫 activity alert. 8일 관찰.",
        "original_control_note": "원본 경보는 실제 이상 정답이 없으므로 오탐으로 단정하지 않고 경보 발생 빈도로만 기록하며, 시나리오 탐지 중 원본 동일 기간 경보 사례를 별도 표기했다.",
        "participants_eligible": int(len(metas)), "participants": metas,
        "summary": summary,
        "per_participant_file": "per_participant_detection.csv",
        "note": "PMData에는 복지 위기 정답 라벨이 없으므로 탐지율은 인위적 주입 시나리오에 대한 통계적 탐지 성능이며 실제 위기 예측 정확도가 아니다.",
    }
    (RESULTS_DIR / "scenario_experiment.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(summary_df[["scenario", "algorithm", "n", "detected", "within_7d_rate", "mean_delay_days_detected", "median_delay_days_detected", "missed"]].to_string(index=False))
    print("participants", len(metas))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
