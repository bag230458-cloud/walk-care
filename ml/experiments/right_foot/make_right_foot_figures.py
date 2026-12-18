from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[3]
EXP = ROOT / "ml" / "experiments" / "right_foot"
OUT = EXP / "outputs"
FIG = EXP / "figures"
FIG.mkdir(parents=True, exist_ok=True)

for fp in ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"):
    if Path(fp).exists():
        try:
            font_manager.fontManager.addfont(fp)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=fp).get_name()
            break
        except Exception:
            pass
plt.rcParams["axes.unicode_minus"] = False


def watermark(fig, text="실측 자유 보행 CSV · 정답 라벨 없음 — 모델 출력은 추정 상태이며 실측 정확도/F1이 아님"):
    fig.text(0.5, 0.012, text, ha="center", va="bottom", fontsize=8.5, color="#b91c1c", alpha=0.85)


def save(fig, name, note=None):
    watermark(fig, note or "실측 자유 보행 CSV · 정답 라벨 없음 — 모델 출력은 추정 상태이며 실측 정확도/F1이 아님")
    fig.tight_layout(rect=(0, 0.045, 1, 1))
    fig.savefig(FIG / name, dpi=160)
    plt.close(fig)


def main() -> None:
    data = np.load(OUT / "actual_processed.npz")
    rel = data["rel_sec"]
    acc = data["accel_m_s2"]
    gyro_raw = data["gyro_rad_s"]
    gyro_bc = data["gyro_bias_corrected_rad_s"]
    fsr = data["fsr_adc"]
    pred = pd.read_csv(OUT / "actual_predictions_right_models.csv")
    summary = json.loads((OUT / "actual_inference_summary.json").read_text(encoding="utf-8"))
    lm = pred[(pred.model_name == "right_cnn_lstm") & (pred.input_variant == "raw")].sort_values("window_index")

    # 1 accel
    fig, ax = plt.subplots(figsize=(12, 4.2))
    for i, label in enumerate(("ax", "ay", "az")):
        ax.plot(rel, acc[:, i], linewidth=0.8, label=label)
    ax.set_title("실제 오른발 가속도 시계열 (m/s², 중력 포함, 50Hz)")
    ax.set_xlabel("기록 시작 후 시간 (s)")
    ax.set_ylabel("가속도 (m/s²)")
    ax.grid(alpha=0.25); ax.legend(ncol=3)
    save(fig, "01_actual_right_accel_timeseries.png")

    # 2 gyro
    fig, ax = plt.subplots(figsize=(12, 4.2))
    for i, label in enumerate(("gx", "gy", "gz")):
        ax.plot(rel, gyro_bc[:, i], linewidth=0.8, label=f"{label} (bias corrected)")
    ax.set_title("실제 오른발 각속도 시계열 (rad/s, 초기 정지 구간 자이로 bias 보정)")
    ax.set_xlabel("기록 시작 후 시간 (s)")
    ax.set_ylabel("각속도 (rad/s)")
    bias = summary["initial_rest_and_orientation"]["gyro_bias_rad_s"]
    ax.text(0.01, 0.98, "gyro bias (rad/s): " + ", ".join(f"{v:.4f}" for v in bias), transform=ax.transAxes, va="top", fontsize=8)
    ax.grid(alpha=0.25); ax.legend(ncol=3)
    save(fig, "02_actual_right_gyro_timeseries.png")

    # 3 pressure
    fig, ax = plt.subplots(figsize=(12, 4.2))
    ax.plot(rel, fsr[:, 0], linewidth=0.8, label="fsr_heel ADC")
    ax.plot(rel, fsr[:, 1], linewidth=0.8, label="fsr_ball ADC")
    ax.axhline(4095, color="#b91c1c", linestyle="--", linewidth=1, label="ADC 4095 saturation")
    ax.set_ylim(-100, 4250)
    ax.set_title("실제 오른발 FSR402 압력 시계열 (ADC 0~4095, kgf 환산 없음)")
    ax.set_xlabel("기록 시작 후 시간 (s)")
    ax.set_ylabel("ADC 원시값")
    sat = summary["fsr_saturation"]
    ax.text(0.99, 0.95, f"포화율 heel {sat['heel_saturation_ratio']*100:.1f}% / ball {sat['ball_saturation_ratio']*100:.1f}%", transform=ax.transAxes, ha="right", va="top", fontsize=8)
    ax.grid(alpha=0.25); ax.legend(loc="center right", fontsize=8)
    save(fig, "03_actual_right_pressure_timeseries.png")

    # 4 CNN-LSTM walking probability
    fig, ax = plt.subplots(figsize=(11, 4.3))
    for variant, style, color in (("raw", "-", "#1f6b4f"), ("bias_corrected", "--", "#2e5d7a")):
        s = pred[(pred.model_name == "right_cnn_lstm") & (pred.input_variant == variant)].sort_values("window_index")
        ax.plot(s["end_sec"], s["prob_walking"], style, marker="o", markersize=2.8, linewidth=1.2, color=color, label=f"walking prob ({variant})")
    ax.axhline(0.7, color="#b45309", linestyle=":", linewidth=1, label="confidence threshold 0.70")
    ax.axhline(0.5, color="#6b7280", linestyle="--", linewidth=0.8, label="0.5")
    ax.set_ylim(-0.02, 1.02)
    ax.set_title("오른발 전용 CNN-LSTM 걷기 예측 확률 시계열 (실측 외부 테스트)")
    ax.set_xlabel("2초 창 종료 시각 (s)")
    ax.set_ylabel("P(walking)")
    ax.grid(alpha=0.25); ax.legend(fontsize=8, ncol=2)
    save(fig, "04_actual_cnn_lstm_walking_probability.png")

    # 5 state intervals (model rows)
    fig, ax = plt.subplots(figsize=(12, 3.8))
    colors = {"walking": "#1f6b4f", "standing": "#2e5d7a", "hold": "#d1d5db"}
    rows = [("right_cnn_lstm", "CNN-LSTM"), ("right_cnn1d", "1D-CNN"), ("right_lr", "LR")]
    for row_idx, (mkey, label) in enumerate(rows):
        s = pred[(pred.model_name == mkey) & (pred.input_variant == "raw")].sort_values("window_index")
        for _, r in s.iterrows():
            state = "hold" if pd.isna(r["label"]) else str(r["label"])
            ax.barh(row_idx, 1.0, left=float(r["start_sec"]), height=0.55, color=colors.get(state, "#d1d5db"), edgecolor="none")
    ax.set_yticks(range(len(rows)), [x[1] for x in rows])
    ax.set_xlabel("시간 (s)")
    ax.set_title("걷기·서 있기·보류 상태 구간 (실측 오른발 전용 모델, 원본 입력)")
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=colors["walking"], label="walking"), Patch(color=colors["standing"], label="standing"), Patch(color=colors["hold"], label="hold/low-confidence")], ncol=3, fontsize=8)
    ax.grid(axis="x", alpha=0.2)
    save(fig, "05_actual_state_intervals.png")

    # 6 combined same time axis
    fig, axes = plt.subplots(4, 1, figsize=(12, 10), sharex=True)
    axes[0].plot(rel, np.linalg.norm(acc, axis=1), linewidth=0.8, color="#1f6b4f", label="|accel|")
    axes[0].set_ylabel("m/s²")
    axes[0].set_title("IMU·압력·모델 예측 동일 시간축 비교 (실측 오른발)")
    axes[0].legend(loc="upper right", fontsize=8); axes[0].grid(alpha=0.2)
    axes[1].plot(rel, np.linalg.norm(gyro_bc, axis=1), linewidth=0.8, color="#2e5d7a", label="|gyro| (bias corrected)")
    axes[1].set_ylabel("rad/s"); axes[1].legend(loc="upper right", fontsize=8); axes[1].grid(alpha=0.2)
    axes[2].plot(rel, fsr[:, 0], linewidth=0.7, label="heel ADC")
    axes[2].plot(rel, fsr[:, 1], linewidth=0.7, label="ball ADC")
    axes[2].axhline(4095, color="#b91c1c", linestyle="--", linewidth=0.8)
    axes[2].set_ylabel("ADC"); axes[2].set_ylim(-100, 4250); axes[2].legend(loc="upper right", fontsize=8); axes[2].grid(alpha=0.2)
    for variant, style, color in (("raw", "-", "#1f6b4f"), ("bias_corrected", "--", "#2e5d7a")):
        s = pred[(pred.model_name == "right_cnn_lstm") & (pred.input_variant == variant)].sort_values("window_index")
        axes[3].plot(s["end_sec"], s["prob_walking"], style, linewidth=1.0, label=f"CNN-LSTM P(walking) {variant}", color=color)
    axes[3].axhline(0.7, color="#b45309", linestyle=":", linewidth=1)
    axes[3].set_ylim(-0.02, 1.02); axes[3].set_ylabel("P(walking)"); axes[3].set_xlabel("기록 시작 후 시간 (s)")
    axes[3].legend(loc="upper right", fontsize=8); axes[3].grid(alpha=0.2)
    save(fig, "06_actual_imu_pressure_model_combined.png")

    # 7 SIMUL comparison
    comp = pd.read_csv(OUT / "two_foot_vs_right_foot_metrics.csv")
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    for ax, col, title in ((axes[0], "val_macro_f1", "Validation Macro F1"), (axes[1], "test_macro_f1", "Test Macro F1")):
        x = np.arange(len(comp))
        bars = ax.bar(x, comp[col], color=["#6b7280", "#6b7280", "#6b7280", "#1f6b4f", "#2e5d7a", "#a55a0a"][:len(comp)])
        ax.set_xticks(x, comp["model"], rotation=25, ha="right", fontsize=8)
        ax.set_ylim(max(0.0, float(comp[col].min()) - 0.01), 1.002)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.25)
        for b, v in zip(bars, comp[col]):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.0005, f"{v:.4f}", ha="center", va="bottom", fontsize=7)
    fig.suptitle("SIMUL 평가: 양발 12채널 모델 vs 오른발 6채널 전용 모델 (동일 참여자 분할·테스트 윈도우)", fontsize=11)
    watermark(fig, "SIMUL 공개 데이터 평가 결과 · 실제 아두이노 데이터는 라벨이 없어 평가에 사용하지 않음")
    fig.tight_layout(rect=(0, 0.05, 1, 0.95))
    fig.savefig(FIG / "07_simul_two_foot_vs_right_foot_performance.png", dpi=160)
    plt.close(fig)
    print("saved", sorted(p.name for p in FIG.glob("*.png")))


if __name__ == "__main__":
    main()
