"""PMData Fitbit steps.json 일별 전처리 공통 모듈(실제 0과 누락 구분, 보정/0 채움 없음)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
RAW_DIR = ROOT / "ml" / "data" / "raw" / "pmdata"
PROCESSED_DIR = ROOT / "ml" / "experiments" / "pmdata" / "processed"
RESULTS_DIR = ROOT / "ml" / "experiments" / "pmdata" / "results"
FIGURES_DIR = ROOT / "ml" / "experiments" / "pmdata" / "figures"
MINUTES_PER_DAY = 1440
MIN_OBSERVED_MINUTES = 360  # 분석용 기준: 6시간(25%) 이상 관측된 날만 유효일로 사용(공식/임상 기준 아님)
BASELINE_DAYS = 28
MIN_PRIOR_VALID_FOR_SCENARIO = 28
FOLLOWUP_DAYS = 8  # change day=0부터 7일차까지 관찰(7일 이내 지표는 delay<=7)


def participant_dirs(raw_dir: Path = RAW_DIR) -> list[tuple[str, Path]]:
    out = []
    for p in sorted(raw_dir.glob("p*")):
        f = p / "steps.json"
        if f.is_file():
            out.append((p.name, f))
    return out


def load_participant_daily(participant_id: str, path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    df = pd.DataFrame(raw)
    if list(df.columns) != ["dateTime", "value"]:
        raise ValueError(f"unexpected steps.json columns: {list(df.columns)}")
    df["dt"] = pd.to_datetime(df["dateTime"], errors="coerce")
    df["steps"] = pd.to_numeric(df["value"], errors="coerce")
    invalid_rows = int(df["dt"].isna().sum() + df["steps"].isna().sum())
    df = df.dropna(subset=["dt", "steps"]).copy()
    df["date"] = df["dt"].dt.date
    # 중복 timestamp 처리: 같은 값은 1개로 합치고, 서로 다른 값은 그 날짜를 제외(임의 선택 금지)
    grouped = df.groupby("dt")["steps"]
    nunique = grouped.nunique()
    duplicate_times = nunique[nunique > 1].index
    conflict_dates = {ts.date() for ts in duplicate_times}
    unique_df = df.sort_values("dt").drop_duplicates("dt", keep="first")
    duplicate_rows_dropped = int(len(df) - len(unique_df))
    # 실제 0은 유지, 빠진 분은 0으로 채우지 않음
    agg = unique_df.groupby("date").agg(
        observed_minutes=("dt", "nunique"),
        observed_steps=("steps", "sum"),
        actual_zero_minutes=("steps", lambda s: int((s == 0).sum())),
    )
    date_min = min(df["date"])
    date_max = max(df["date"])
    calendar = pd.date_range(date_min, date_max, freq="D").date
    rows = []
    for d in calendar:
        if d in agg.index:
            rec = agg.loc[d]
            obs = int(rec["observed_minutes"]); obs_steps = float(rec["observed_steps"]); zero = int(rec["actual_zero_minutes"])
        else:
            obs = 0; obs_steps = None; zero = 0
        conflict = d in conflict_dates
        valid = bool(obs >= MIN_OBSERVED_MINUTES and not conflict)
        if valid:
            quality = "valid"
            steps = int(round(obs_steps)) if obs_steps is not None else 0
            reason = None
        elif conflict:
            quality = "insufficient"
            steps = None
            reason = "duplicate_conflicting_values"
        elif obs == 0:
            quality = "missing"
            steps = None
            reason = "no_observed_minutes"
        else:
            quality = "insufficient"
            steps = None
            reason = f"observed_minutes_below_{MIN_OBSERVED_MINUTES}"
        rows.append(
            {
                "participant_id": participant_id,
                "date": d,
                "observed_minutes": obs,
                "missing_minutes": MINUTES_PER_DAY - obs,
                "observed_steps": obs_steps,
                "actual_zero_minutes": zero,
                "steps": steps,
                "quality": quality,
                "valid_day": valid,
                "excluded_reason": reason,
                "duplicate_conflict": conflict,
            }
        )
    daily = pd.DataFrame(rows)
    meta = {
        "participant_id": participant_id,
        "raw_rows": int(len(df)),
        "unique_minutes": int(len(unique_df)),
        "date_min": str(date_min),
        "date_max": str(date_max),
        "calendar_days": int(len(calendar)),
        "observed_days": int((daily["observed_minutes"] > 0).sum()),
        "valid_days": int(daily["valid_day"].sum()),
        "missing_days": int((daily["quality"] == "missing").sum()),
        "insufficient_days": int((daily["quality"] == "insufficient").sum()),
        "duplicate_rows_dropped": duplicate_rows_dropped,
        "conflicting_duplicate_times": int(len(duplicate_times)),
        "conflict_dates": sorted(str(d) for d in conflict_dates),
        "invalid_raw_rows": invalid_rows,
        "excluded_validity_days": int(len(daily) - daily["valid_day"].sum()),
    }
    return daily, meta


def build_all_daily(raw_dir: Path = RAW_DIR) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    frames, metas = [], []
    for pid, path in participant_dirs(raw_dir):
        daily, meta = load_participant_daily(pid, path)
        frames.append(daily); metas.append(meta)
    return pd.concat(frames, ignore_index=True), metas


def activity_records(daily: pd.DataFrame) -> list[dict[str, Any]]:
    """app.activity.evaluate_activity 입력 형식. 유효일만 steps를 넣고 결측/불충분은 None."""
    out = []
    for _, r in daily.sort_values("date").iterrows():
        out.append({"date": str(r["date"]), "steps": None if pd.isna(r["steps"]) else int(r["steps"]), "quality": str(r["quality"]), "scheduled": True})
    return out


def load_processed_daily() -> pd.DataFrame:
    p = PROCESSED_DIR / "daily_steps.csv"
    if not p.is_file():
        raise FileNotFoundError(f"먼저 PMData EDA 전처리를 실행해 주세요: {p}")
    df = pd.read_csv(p, parse_dates=["date"])
    df["date"] = df["date"].dt.date
    return df


def save_processed(daily: pd.DataFrame, metas: list[dict[str, Any]]) -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    daily.to_csv(PROCESSED_DIR / "daily_steps.csv", index=False)
    (PROCESSED_DIR / "participant_meta.json").write_text(json.dumps(metas, ensure_ascii=False, indent=2), encoding="utf-8")
    (PROCESSED_DIR / "preprocessing_config.json").write_text(json.dumps({"minutes_per_day": MINUTES_PER_DAY, "min_observed_minutes": MIN_OBSERVED_MINUTES, "valid_day_rule": "observed_minutes >= 360 and no conflicting duplicate minute values; missing minutes not filled with 0; actual 0-minute values preserved", "baseline_days": BASELINE_DAYS, "scenario_min_prior_valid_days": MIN_PRIOR_VALID_FOR_SCENARIO, "followup_days": FOLLOWUP_DAYS, "note": "분석용 기준이며 PMData 공식/임상 유효 기준이 아니다."}, ensure_ascii=False, indent=2), encoding="utf-8")
