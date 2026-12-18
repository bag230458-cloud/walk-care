"""PMData Fitbit steps.json EDA·전처리·그래프 생성."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.experiments.pmdata.pmdata_common import (
    BASELINE_DAYS, FIGURES_DIR, MIN_OBSERVED_MINUTES, PROCESSED_DIR, RAW_DIR, RESULTS_DIR,
    activity_records, build_all_daily, load_processed_daily, participant_dirs, save_processed,
)
from app import activity, baseline

for fp in ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"):
    if Path(fp).exists():
        try:
            font_manager.fontManager.addfont(fp); plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name(); break
        except Exception:
            pass
plt.rcParams["axes.unicode_minus"] = False


def minute_hourly(raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    rows = []
    for pid, path in participant_dirs(raw_dir):
        raw = json.loads(path.read_text(encoding="utf-8"))
        df = pd.DataFrame(raw)
        df["dt"] = pd.to_datetime(df["dateTime"], errors="coerce")
        df["steps"] = pd.to_numeric(df["value"], errors="coerce")
        df = df.dropna(subset=["dt", "steps"])
        # 같은 시각 같은 값 중복은 1회; 다른 값 충돌 날짜는 EDA 시간대 집계에서 제외
        conflict_dates = {ts.date() for ts in df.groupby("dt")["steps"].nunique().loc[lambda s: s > 1].index}
        df = df.sort_values("dt").drop_duplicates("dt", keep="first")
        df["date"] = df["dt"].dt.date
        df = df[~df["date"].isin(conflict_dates)]
        df["hour"] = df["dt"].dt.hour
        df["weekday"] = df["dt"].dt.day_of_week
        rows.append(df[["date", "hour", "weekday", "steps"]].assign(participant_id=pid))
    return pd.concat(rows, ignore_index=True)


def add_annotations(fig, text="PMData 공개 Fitbit steps.json 기반 분석 · 실제 0과 누락 분리(누락 0 채움 없음)"):
    fig.text(0.5, 0.012, text, ha="center", va="bottom", fontsize=8, color="#374151")


def main() -> int:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True); RESULTS_DIR.mkdir(parents=True, exist_ok=True); FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    daily, metas = build_all_daily()
    save_processed(daily, metas)
    valid = daily[daily["valid_day"]].copy()
    # 참여자별 요약
    summary_rows = []
    for pid in sorted(daily["participant_id"].unique()):
        g = daily[daily["participant_id"] == pid]
        v = g[g["valid_day"]]
        steps = v["steps"].to_numpy(dtype=float)
        if len(steps):
            med = float(np.median(steps)); mad = float(np.median(np.abs(steps - med))); std = float(np.std(steps, ddof=1)) if len(steps) > 1 else 0.0
            mean = float(np.mean(steps))
        else:
            med = mad = std = mean = None
        # 최대 연속 결측 일수
        flags = (~g["excluded_reason"].isna()).to_numpy() | (g["quality"] == "missing").to_numpy()
        missing_flags = (g["quality"] == "missing").to_numpy()
        def streak(flags):
            best = cur = 0
            for f in flags:
                cur = cur + 1 if f else 0; best = max(best, cur)
            return best
        summary_rows.append({
            "participant_id": pid, "calendar_days": int(len(g)), "observed_days": int((g["observed_minutes"] > 0).sum()),
            "valid_days": int(len(v)), "missing_days": int((g["quality"] == "missing").sum()), "insufficient_days": int((g["quality"] == "insufficient").sum()),
            "valid_rate": float(len(v) / len(g)) if len(g) else None,
            "mean_valid_steps": mean, "median_valid_steps": med, "std_valid_steps": std, "mad_valid_steps": mad,
            "mean_observed_minutes": float(g["observed_minutes"].mean()), "valid_day_mean_observed_minutes": float(v["observed_minutes"].mean()) if len(v) else None,
            "missing_rate_all_minutes": float(1.0 - g["observed_minutes"].sum() / (len(g) * 1440)),
            "max_consecutive_missing_days": streak(missing_flags),
            "max_consecutive_excluded_or_missing_days": streak(flags),
            "duplicate_conflict_days": int(g["duplicate_conflict"].sum()),
        })
    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_csv(RESULTS_DIR / "participant_summary.csv", index=False)
    # 시간대/요일 패턴 (유효일의 관측 분만 사용; 누락 분 0 채움 없음): 관측 분당 평균 걸음 수로 정규화
    mins = minute_hourly()
    daily_dates = set(zip(daily.loc[daily["valid_day"], "participant_id"], daily.loc[daily["valid_day"], "date"]))
    mins = mins[[(pid, d) in daily_dates for pid, d in zip(mins["participant_id"], mins["date"])]].copy()
    hourly = mins.groupby(["participant_id", "hour"])["steps"].agg(["sum", "count"]).reset_index()
    hourly["mean_steps_per_observed_minute"] = hourly["sum"] / hourly["count"]
    hourly.to_csv(RESULTS_DIR / "hourly_pattern.csv", index=False)
    weekday = mins.groupby(["participant_id", "weekday"])["steps"].agg(["sum", "count"]).reset_index()
    weekday["mean_steps_per_observed_minute"] = weekday["sum"] / weekday["count"]
    weekday.to_csv(RESULTS_DIR / "weekday_pattern.csv", index=False)
    # 시간대별 평균 히트맵용
    hour_pivot = hourly.pivot(index="participant_id", columns="hour", values="mean_steps_per_observed_minute").reindex(sorted(daily["participant_id"].unique()))
    hour_pivot.to_csv(RESULTS_DIR / "hourly_heatmap_values.csv")
    # 일별 요약 stats
    overview = {
        "source": "PMData Fitbit steps.json only (official: https://datasets.simula.no/pmdata/, OSF: https://osf.io/vx4bk/)",
        "license": "CC BY 4.0", "citation": "https://dl.acm.org/doi/10.1145/3339825.3394926",
        "participants_downloaded": len(metas),
        "preprocessing": {"min_observed_minutes_valid_day": MIN_OBSERVED_MINUTES, "valid_day_rule": "observed_minutes>=360 and no conflicting duplicate minute values; actual 0 preserved; missing minutes not filled", "calendar_total_days": int(len(daily)), "valid_days": int(daily["valid_day"].sum()), "missing_days": int((daily["quality"] == "missing").sum()), "insufficient_days": int((daily["quality"] == "insufficient").sum()), "excluded_days": int((~daily["valid_day"]).sum()), "duplicate_rows_dropped": int(sum(m["duplicate_rows_dropped"] for m in metas)), "conflict_dates": sorted({d for m in metas for d in m["conflict_dates"]})},
        "participants": summary_df.to_dict(orient="records"),
        "participant_metas": metas,
        "overall_valid_day_steps": {
            "n": int(len(valid)), "mean": float(valid["steps"].mean()) if len(valid) else None, "median": float(valid["steps"].median()) if len(valid) else None,
            "std": float(valid["steps"].std(ddof=1)) if len(valid) > 1 else None,
            "mad": float(np.median(np.abs(valid["steps"].to_numpy(float) - np.median(valid["steps"].to_numpy(float))))) if len(valid) else None,
        },
    }
    (RESULTS_DIR / "eda_summary.json").write_text(json.dumps(overview, ensure_ascii=False, indent=2), encoding="utf-8")

    # Graph 1 참여자별 장기 활동량 시계열
    pids = sorted(daily["participant_id"].unique())
    fig, axes = plt.subplots(4, 4, figsize=(18, 11), sharex=False)
    for ax, pid in zip(axes.ravel(), pids):
        g = daily[daily["participant_id"] == pid].sort_values("date")
        v = g[g["valid_day"]]
        ax.plot(pd.to_datetime(v["date"]), v["steps"], marker=".", linewidth=0.8, color="#1f6b4f", label="유효 관찰일")
        miss = g[g["quality"] == "missing"]
        if len(miss):
            ax.scatter(pd.to_datetime(miss["date"]), [0] * len(miss), s=8, color="#b91c1c", marker="x", label="결측(0 아님)")
        ax.set_title(f"{pid} (유효 {len(v)}일)", fontsize=9)
        ax.tick_params(axis="x", labelrotation=35, labelsize=6); ax.grid(alpha=0.2)
    fig.suptitle("PMData 참여자별 장기 일일 걸음 수 (실제 공개 데이터, Fitbit steps.json)", fontsize=14)
    add_annotations(fig, "PMData 원본 공개 데이터 · 유효일=관측 360분 이상 · 결측일은 선을 잇지 않고 x 표시 · 인위적 감소 없음")
    fig.tight_layout(rect=(0, 0.035, 1, 0.95)); fig.savefig(FIGURES_DIR / "01_participant_activity_timeseries.png", dpi=150); plt.close(fig)

    # Graph 2 개인별 걸음 수 분포
    fig, ax = plt.subplots(figsize=(13, 4.8))
    data = [valid[valid["participant_id"] == pid]["steps"].to_numpy(float) for pid in pids]
    ax.boxplot(data, tick_labels=pids, showfliers=False)
    ax.set_title("PMData 참여자별 유효 관찰일 걸음 수 분포")
    ax.set_ylabel("관찰 걸음 수/일"); ax.grid(axis="y", alpha=0.25)
    add_annotations(fig); fig.tight_layout(rect=(0, 0.045, 1, 1)); fig.savefig(FIGURES_DIR / "02_participant_step_distribution.png", dpi=150); plt.close(fig)

    # Graph 3 시간대별 활동 히트맵 (관측 분당 평균 걸음)
    fig, ax = plt.subplots(figsize=(13, 5.5))
    im = ax.imshow(hour_pivot.to_numpy(dtype=float), aspect="auto", cmap="YlGnBu")
    ax.set_yticks(range(len(hour_pivot.index)), hour_pivot.index); ax.set_xticks(range(24), [f"{h:02d}" for h in range(24)])
    ax.set_xlabel("시간대(시)"); ax.set_ylabel("참여자"); ax.set_title("시간대별 활동 패턴 — 유효일 관측 분당 평균 걸음 수 (누락 분은 0으로 채우지 않음)")
    fig.colorbar(im, ax=ax, label="걸음/관측분")
    add_annotations(fig); fig.tight_layout(rect=(0, 0.045, 1, 1)); fig.savefig(FIGURES_DIR / "03_hourly_activity_heatmap.png", dpi=150); plt.close(fig)

    # Graph 4 실제 활동량 vs 개인 기준선(예: 유효일 가장 많은 참여자 p01)
    example_pid = max(pids, key=lambda p: int((daily[(daily.participant_id == p) & daily.valid_day]).shape[0]))
    g = daily[daily["participant_id"] == example_pid].sort_values("date")
    recs = activity_records(g)
    res = baseline.evaluate_personal_baseline(recs, start_date=str(g["date"].iloc[0]), end_date=str(g["date"].iloc[-1]), final_through=str(g["date"].iloc[-1]), source_kind="pmdata")
    items = pd.DataFrame(res["items"]); items["date"] = pd.to_datetime(items["date"])
    fig, ax = plt.subplots(figsize=(14, 4.6))
    ax.plot(items["date"], items["steps"], marker=".", linewidth=0.8, color="#1f6b4f", label="관찰 걸음 수(유효일)")
    ax.plot(items["date"], items["m"], linestyle="--", color="#374151", label="직전 유효일 기준선 중앙값 m")
    ax.set_title(f"실제 PMData 원본 활동량과 개인 기준선 비교 ({example_pid})")
    ax.set_ylabel("걸음 수/일"); ax.grid(alpha=0.25); ax.legend(fontsize=8)
    add_annotations(fig, "PMData 원본 데이터 · 정답 라벨 없음 · 기준선은 과거 유효일만 사용(시간순)")
    fig.tight_layout(rect=(0, 0.045, 1, 1)); fig.savefig(FIGURES_DIR / "04_actual_vs_personal_baseline.png", dpi=150); plt.close(fig)

    # Graph 5/6/7/8는 scenario_results 있으면 생성, 없으면 나중에 생성
    print(json.dumps({"participants": len(metas), "calendar_days": len(daily), "valid_days": int(daily["valid_day"].sum()), "missing_days": int((daily["quality"] == "missing").sum()), "insufficient_days": int((daily["quality"] == "insufficient").sum()), "excluded_days": int((~daily["valid_day"]).sum()), "example_pid": example_pid, "saved": str(FIGURES_DIR)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
