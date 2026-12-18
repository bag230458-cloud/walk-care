"""PMData 시나리오 결과 그래프(원본 vs 인위적 감소 명확히 구분)."""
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

from app import activity
from ml.experiments.pmdata.pmdata_common import FIGURES_DIR, RESULTS_DIR, activity_records, load_processed_daily

for fp in ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"):
    if Path(fp).exists():
        try:
            font_manager.fontManager.addfont(fp); plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name(); break
        except Exception:
            pass
plt.rcParams["axes.unicode_minus"] = False

ALG_KO = {"mad_z_only": "MAD Z 단독", "cusum_only": "CUSUM 단독", "combined": "MAD+CUSUM 결합"}
SCEN_KO = {"drop_20pct_7d": "20% 급감", "drop_40pct_7d": "40% 급감", "drop_60pct_7d": "60% 급감", "drop_80pct_7d": "80% 급감", "gradual_60pct_7d": "7일 점진 60%"}


def example_series(details: pd.DataFrame, daily: pd.DataFrame, pid: str, scenario: str, start_iso: str, n_prior: int = 21):
    g = daily[daily["participant_id"] == pid].sort_values("date").reset_index(drop=True)
    dates = list(g["date"])
    start = pd.Timestamp(start_iso).date()
    idx = dates.index(start)
    # 원본 전체에서 시간순 기준선 계산(과거 데이터만 사용)
    orig_records = activity_records(g)
    orig_res = activity.evaluate_activity(orig_records, start_date=str(dates[0]), end_date=str(dates[-1]), final_through=str(dates[-1]))
    orig_items = {it["date"]: it for it in orig_res["items"]}
    base_dates = dates[max(0, idx - n_prior):idx]
    scen_dates = dates[idx:idx + 8]
    dates_plot = base_dates + scen_dates
    steps, m, z, s, sig = [], [], [], [], []
    det = details[(details.participant_id == pid) & (details.scenario == scenario)].set_index("date")
    for d in dates_plot:
        iso = d.isoformat()
        if d in base_dates:
            it = orig_items.get(iso, {})
            steps.append(it.get("steps")); m.append(it.get("m")); z.append(it.get("z")); s.append(it.get("s")); sig.append(bool(it.get("activity_signal")))
        else:
            it = det.loc[iso] if iso in det.index else None
            if it is not None:
                steps.append(None if pd.isna(it["steps"]) else it["steps"]); m.append(it["m"]); z.append(it["z"]); s.append(it["s"]); sig.append(bool(it["activity_signal"]))
            else:
                steps.append(None); m.append(None); z.append(None); s.append(None); sig.append(False)
    x = [pd.Timestamp(d) for d in dates_plot]
    return x, dates_plot, steps, m, z, s, sig, base_dates, scen_dates


def main() -> int:
    details = pd.read_csv(RESULTS_DIR / "scenario_daily_details.csv")
    daily = load_processed_daily()
    # Graph 5: 급감 시나리오의 Modified Z-score 변화 (p01, 60% 급감)
    pid, scen, start_iso = "p01", "drop_60pct_7d", "2019-11-29"
    x, dates_plot, steps, m, z, s, sig, base_dates, scen_dates = example_series(details, daily, pid, scen, start_iso)
    fig, ax = plt.subplots(figsize=(12, 4.8))
    orig_steps = []
    for d in dates_plot:
        rows = daily[(daily.participant_id == pid) & (daily.date == d)]
        orig_steps.append(None if rows.empty or pd.isna(rows.iloc[0]["steps"]) else rows.iloc[0]["steps"])
    ax.plot(x, orig_steps, color="#6b7280", linestyle="--", marker="o", markersize=3, label="원본 PMData 관찰 걸음 수")
    ax.plot(x, steps, color="#b91c1c", marker="o", markersize=3, label="인위적 60% 급감 실험 데이터(7일)")
    ax.axvspan(pd.Timestamp(scen_dates[0]), pd.Timestamp(scen_dates[-1]), color="#fecaca", alpha=0.35, label="인위적 감소 주입 구간(원본 보존)")
    ax.set_ylabel("걸음 수/일"); ax.set_xlabel("날짜"); ax.grid(alpha=0.25)
    ax2 = ax.twinx()
    ax2.plot(x, z, color="#1f6b4f", linewidth=1.2, marker=".", label="Modified Z-score")
    ax2.axhline(-3.5, color="#1f6b4f", linestyle=":", linewidth=1)
    ax2.set_ylabel("Modified Z-score")
    ax.set_title(f"실제 PMData 원본과 인위적 60% 활동 감소 실험에서의 Modified Z-score 변화 ({pid})")
    lines = ax.get_legend_handles_labels()[0] + ax2.get_legend_handles_labels()[0]
    labels = ax.get_legend_handles_labels()[1] + ax2.get_legend_handles_labels()[1]
    ax.legend(lines, labels, fontsize=7, loc="best")
    fig.text(0.5, 0.012, "회색 점선=PMData 원본(정답 라벨 없음) · 빨간 실선=인위적 감소 실험 데이터 · 회색 음영=감소 주입 구간(7일)", ha="center", va="bottom", fontsize=8, color="#374151")
    fig.tight_layout(rect=(0, 0.05, 1, 1)); fig.savefig(FIGURES_DIR / "05_sharp_decline_modified_z_example.png", dpi=150); plt.close(fig)

    # Graph 6: 점진적 감소 CUSUM 변화 (p01)
    scen_g = "gradual_60pct_7d"
    x, dates_plot, steps, m, z, s, sig, base_dates, scen_dates = example_series(details, daily, pid, scen_g, start_iso)
    fig, ax = plt.subplots(figsize=(12, 4.8))
    orig_steps = []
    for d in dates_plot:
        rows = daily[(daily.participant_id == pid) & (daily.date == d)]
        orig_steps.append(None if rows.empty or pd.isna(rows.iloc[0]["steps"]) else rows.iloc[0]["steps"])
    ax.plot(x, orig_steps, color="#6b7280", linestyle="--", marker="o", markersize=3, label="원본 PMData 관찰 걸음 수")
    ax.plot(x, steps, color="#a55a0a", marker="o", markersize=3, label="인위적 7일 점진 감소 실험 데이터(최대 60%)")
    ax.axvspan(pd.Timestamp(scen_dates[0]), pd.Timestamp(scen_dates[-1]), color="#fde68a", alpha=0.35, label="인위적 점진 감소 주입 구간")
    ax.set_ylabel("걸음 수/일"); ax.set_xlabel("날짜"); ax.grid(alpha=0.25)
    ax2 = ax.twinx()
    ax2.plot(x, s, color="#2e5d7a", linewidth=1.2, marker=".", label="CUSUM S")
    ax2.axhline(4.0, color="#2e5d7a", linestyle=":", linewidth=1)
    ax2.set_ylabel("CUSUM S")
    ax.set_title(f"실제 PMData 원본과 인위적 7일 점진 감소 실험에서의 CUSUM 변화 ({pid})")
    lines = ax.get_legend_handles_labels()[0] + ax2.get_legend_handles_labels()[0]
    labels = ax.get_legend_handles_labels()[1] + ax2.get_legend_handles_labels()[1]
    ax.legend(lines, labels, fontsize=7, loc="best")
    fig.text(0.5, 0.012, "회색 점선=PMData 원본(정답 라벨 없음) · 주황 실선=인위적 점진 감소 실험 데이터 · 노랑 음영=감소 주입 구간(7일)", ha="center", va="bottom", fontsize=8, color="#374151")
    fig.tight_layout(rect=(0, 0.05, 1, 1)); fig.savefig(FIGURES_DIR / "06_gradual_decline_cusum_example.png", dpi=150); plt.close(fig)

    # Graph 7: 알고리즘별 탐지율 비교 (감소 시나리오)
    summ = pd.read_csv(RESULTS_DIR / "algorithm_performance_summary.csv")
    decline = list(SCEN_KO.keys())
    algs = ["mad_z_only", "cusum_only", "combined"]
    fig, ax = plt.subplots(figsize=(12, 4.6))
    width = 0.25; xpos = np.arange(len(decline))
    colors = {"mad_z_only": "#6b7280", "cusum_only": "#2e5d7a", "combined": "#1f6b4f"}
    for j, alg in enumerate(algs):
        vals = []
        for sc in decline:
            row = summ[(summ.scenario == sc) & (summ.algorithm == alg)]
            vals.append(float(row.iloc[0]["within_7d_rate"]) if len(row) else np.nan)
        bars = ax.bar(xpos + (j - 1) * width, vals, width=width, color=colors[alg], label=ALG_KO[alg])
        for b, v in zip(bars, vals):
            if not np.isnan(v):
                ax.text(b.get_x() + b.get_width()/2, v + 0.02, f"{v*100:.1f}%", ha="center", fontsize=7)
    ax.set_xticks(xpos, [SCEN_KO[s] for s in decline])
    ax.set_ylim(0, 1.12); ax.set_ylabel("7일 이내 탐지율"); ax.set_title("인위적 활동 감소 시나리오별 7일 이내 탐지율 (PMData 16명)")
    ax.legend(fontsize=8); ax.grid(axis="y", alpha=0.25)
    fig.text(0.5, 0.012, "원본 PMData에 인위적 감소를 주입한 실험 데이터 · PMData 원본에는 복지 위기 정답 라벨 없음", ha="center", va="bottom", fontsize=8, color="#374151")
    fig.tight_layout(rect=(0, 0.05, 1, 1)); fig.savefig(FIGURES_DIR / "07_algorithm_detection_rate_comparison.png", dpi=150); plt.close(fig)

    # Graph 8: 감소율별 탐지 지연 비교(탐지된 사례 평균)
    fig, ax = plt.subplots(figsize=(12, 4.6))
    for j, alg in enumerate(algs):
        vals = []
        for sc in decline:
            row = summ[(summ.scenario == sc) & (summ.algorithm == alg)]
            val = row.iloc[0]["mean_delay_days_detected"] if len(row) else np.nan
            vals.append(np.nan if pd.isna(val) else float(val))
        bars = ax.bar(xpos + (j - 1) * width, vals, width=width, color=colors[alg], label=ALG_KO[alg])
        for b, v in zip(bars, vals):
            if not np.isnan(v):
                ax.text(b.get_x() + b.get_width()/2, v + 0.08, f"{v:.1f}일", ha="center", fontsize=7)
    ax.set_xticks(xpos, [SCEN_KO[s] for s in decline])
    ax.set_ylabel("평균 탐지 지연(일, 탐지 사례)"); ax.set_title("활동량 감소 시나리오별 평균 탐지 지연 (7일 이내 탐지 기준)")
    ax.legend(fontsize=8); ax.grid(axis="y", alpha=0.25)
    fig.text(0.5, 0.012, "인위적 감소 실험 데이터 · 탐지된 사례만 평균 계산 · PMData 원본에는 정답 라벨 없음", ha="center", va="bottom", fontsize=8, color="#374151")
    fig.tight_layout(rect=(0, 0.05, 1, 1)); fig.savefig(FIGURES_DIR / "08_detection_delay_by_reduction_rate.png", dpi=150); plt.close(fig)
    print("saved scenario figures 05-08")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
