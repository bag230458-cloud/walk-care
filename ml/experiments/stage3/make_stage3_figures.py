"""3단계 가상 시나리오 그래프 생성 (모든 그래프는 가상 시연 자료임을 명시)."""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import baseline

OUT = ROOT / "ml" / "figures" / "stage3"
OUT.mkdir(parents=True, exist_ok=True)
DATA_OUT = ROOT / "ml" / "experiments" / "stage3"
START = date(2026, 11, 19)
A_WEEK = [1250, 1350, 1450, 1550, 1650, 1750, 1850]
B_WEEK = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
A_INITIAL = A_WEEK * 4
B_INITIAL = B_WEEK * 4

for font_path in ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"):
    if Path(font_path).exists():
        try:
            font_manager.fontManager.addfont(font_path)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=font_path).get_name()
            break
        except Exception:
            pass
plt.rcParams["axes.unicode_minus"] = False


def records(values, start=START):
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


def evaluate(values, *, start=START, end_offset=None):
    recs = records(values, start)
    end = start + timedelta(days=(end_offset if end_offset is not None else len(values) - 1))
    return baseline.evaluate_personal_baseline(recs, start_date=start, end_date=end, final_through=end, source_kind="virtual_demo_30d")


def watermark(fig):
    fig.text(0.5, 0.012, "가상 시연 자료 (VIRTUAL DEMO DATA ONLY) — 실제 어르신·실측 데이터 아님", ha="center", va="bottom", color="#b91c1c", fontsize=9.5, alpha=0.85)


def save(fig, name):
    watermark(fig)
    fig.tight_layout(rect=(0, 0.045, 1, 1))
    fig.savefig(OUT / name, dpi=160)
    plt.close(fig)


def main() -> None:
    scenarios = {
        "A_normal": evaluate(A_INITIAL + [1600, 1550]),
        "B_rapid_and_cumulative": evaluate(B_INITIAL + [1600, 1550]),
        "C_missing": evaluate(B_INITIAL + [None, None, None]),
        "D_gradual": evaluate(B_INITIAL + [3600, 3450, 3300, 3150]),
        "E_recovery": evaluate(B_INITIAL + [1600, 4000]),
        "F_missing_break": evaluate(B_INITIAL + [1600, None, 1550]),
        "G_weekly_repeat": evaluate(B_INITIAL + B_WEEK * 6),
        "zero_steps": evaluate(B_INITIAL + [0, 0]),
    }
    summary = {}
    for name, result in scenarios.items():
        summary[name] = {
            "activity_signals": result["activity_signals"],
            "device_checks": result["device_checks"],
            "items": [
                {
                    "date": it["date"],
                    "day_index": it["day_index"],
                    "steps": it["steps"],
                    "m": it["m"],
                    "z": it["z"],
                    "s": it["s"],
                    "activity_status": it["activity_status"],
                    "result_status": it["result_status"],
                    "activity_signal": it["activity_signal"],
                    "device_check": it["device_check"],
                    "observation_quality": it["observation_quality"],
                }
                for it in result["items"]
            ],
        }
    (DATA_OUT / "stage3_scenarios.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # 1. 개인별 30일 활동량 및 기준선 비교
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    for ax, name, color in ((axes[0], "A_normal", "#1f6b4f"), (axes[1], "B_rapid_and_cumulative", "#a55a0a")):
        items = scenarios[name]["items"]
        xs = [it["date"] for it in items]
        ax.plot(xs, [it["steps"] for it in items], marker="o", markersize=3, color=color, label="일일 걸음 수")
        ax.plot(xs, [it["m"] for it in items], linestyle="--", color="#374151", label="개인 기준선 중앙값 m")
        ax.set_title(f"{name}: 개인별 30일 활동량과 기준선")
        ax.set_ylabel("걸음 수/일")
        ax.tick_params(axis="x", rotation=60, labelsize=7)
        ax.grid(alpha=0.25)
        ax.legend(fontsize=8)
    save(fig, "01_personal_30day_activity_baseline.png")

    # 2. 동일한 1550걸음, 다른 기준선
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    names = ["A (평소 ~1,550)", "B (평소 ~4,000)"]
    medians = [scenarios["A_normal"]["items"][-1]["m"], scenarios["B_rapid_and_cumulative"]["items"][-1]["m"]]
    latest = [scenarios["A_normal"]["items"][-1]["steps"], scenarios["B_rapid_and_cumulative"]["items"][-1]["steps"]]
    x = range(len(names))
    ax.bar([i - 0.18 for i in x], medians, width=0.36, label="평소 기준선 m", color="#9ca3af")
    ax.bar([i + 0.18 for i in x], latest, width=0.36, label="오늘 걸음 수", color="#1f6b4f")
    for i, (m, v) in enumerate(zip(medians, latest)):
        status = scenarios["A_normal" if i == 0 else "B_rapid_and_cumulative"]["items"][-1]["result_status"]
        ax.text(i, max(m, v) + 120, f"오늘 {v}걸음\n{status}", ha="center", fontsize=9)
    ax.set_xticks(list(x), names)
    ax.set_ylabel("걸음 수/일")
    ax.set_title("같은 1,550걸음도 개인 기준선에 따라 결과가 달라짐")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)
    save(fig, "02_same_steps_different_baseline.png")

    # helper series by day index
    def series(name, key):
        its = scenarios[name]["items"]
        return [it["day_index"] for it in its], [it.get(key) for it in its]

    # 3. Modified Z-score 변화
    fig, ax = plt.subplots(figsize=(9.5, 4.5))
    for name, color in (("B_rapid_and_cumulative", "#b91c1c"), ("D_gradual", "#2e5d7a"), ("E_recovery", "#1f6b4f")):
        xs, ys = series(name, "z")
        ax.plot(xs, ys, marker="o", markersize=3, label=name, color=color)
    ax.axhline(-3.5, color="#6b7280", linestyle="--", linewidth=1, label="Z=-3.5")
    ax.axhline(0, color="#d1d5db", linewidth=0.8)
    ax.set_xlim(27, 35)
    ax.set_title("Modified Z-score 변화 — 급락·점진 하락·회복")
    ax.set_xlabel("일차")
    ax.set_ylabel("Modified Z-score")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.25)
    save(fig, "03_modified_z_changes.png")

    # 4. CUSUM 누적 S
    fig, ax = plt.subplots(figsize=(9.5, 4.5))
    for name, color in (("B_rapid_and_cumulative", "#b91c1c"), ("D_gradual", "#2e5d7a"), ("E_recovery", "#1f6b4f")):
        xs, ys = series(name, "s")
        ax.plot(xs, ys, marker="o", markersize=3, label=name, color=color)
    ax.axhline(4.0, color="#6b7280", linestyle="--", linewidth=1, label="S=4")
    ax.set_xlim(27, 35)
    ax.set_title("CUSUM 누적 변화 S — 급락·점진 하락·회복")
    ax.set_xlabel("일차")
    ax.set_ylabel("CUSUM S")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.25)
    save(fig, "04_cusum_s_changes.png")

    # 5. 급격한 감소와 점진적인 감소 비교
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5))
    for ax, name, title, color in ((axes[0], "B_rapid_and_cumulative", "급격한 감소(혼합: rapid+cumulative)", "#b91c1c"), (axes[1], "D_gradual", "점진적인 감소(cumulative)", "#2e5d7a")):
        items = scenarios[name]["items"]
        xs = [it["day_index"] for it in items]
        ax.plot(xs, [it["steps"] for it in items], marker="o", markersize=3, color=color, label="일일 걸음 수")
        ax.plot(xs, [it["m"] for it in items], linestyle="--", color="#374151", label="기준선 m")
        ax.set_xlim(27, max(xs) + 0.5)
        ax.set_title(title)
        ax.set_xlabel("일차")
        ax.set_ylabel("걸음 수/일")
        ax.grid(alpha=0.25)
        alert_days = [it["day_index"] for it in items if it["activity_signal"]]
        for d in alert_days:
            ax.axvline(d, color="#b45309", linestyle=":", alpha=0.7)
        ax.legend(fontsize=8)
    save(fig, "05_rapid_vs_gradual_decline.png")

    # 6. 측정 누락과 실제 활동 감소(0 포함) 비교
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5))
    for ax, name, title, color in ((axes[0], "C_missing", "측정 누락(데이터 없음)", "#6b7280"), (axes[1], "zero_steps", "실제 0걸음(유효 관측)", "#b91c1c")):
        items = scenarios[name]["items"]
        xs = [it["day_index"] for it in items]
        vals = [it["steps"] if it["steps"] is not None else float("nan") for it in items]
        ax.plot(xs, vals, marker="o", markersize=4, color=color, label="일일 걸음 수")
        for it, v in zip(items, vals):
            if it["steps"] is None:
                ax.scatter([it["day_index"]], [0], marker="x", s=55, color="#111827", label="결측(null)")
        ax.set_xlim(27, max(xs) + 0.5)
        ax.set_ylim(-100, 4800)
        ax.set_title(title)
        ax.set_xlabel("일차")
        ax.set_ylabel("걸음 수/일")
        ax.grid(alpha=0.25)
        ax.legend(fontsize=8)
    save(fig, "06_missing_vs_actual_activity.png")
    print("saved", sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
