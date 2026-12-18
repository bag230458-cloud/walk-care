from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.imu_preprocess import preprocess_imu_stream

RAW_DATA = ROOT / "ml" / "data" / "raw" / "SIMUL-dataset-master" / "data" / "by-person"
PROCESSED_DIR = ROOT / "ml" / "data" / "processed"
EVAL_DIR = ROOT / "ml" / "evaluation"
DL_EVAL_DIR = EVAL_DIR / "dl"
FIG_DIR = ROOT / "ml" / "figures"

MODEL_LABELS = {
    "logistic_regression_selected": "Logistic Regression (선택 36특징)",
    "logistic_regression": "Logistic Regression (49특징)",
    "random_forest": "Random Forest",
    "gradient_boosting": "Gradient Boosting",
    "xgboost": "XGBoost",
    "lightgbm": "LightGBM",
    "cnn1d": "1D-CNN",
    "cnn_lstm": "CNN-LSTM",
    "majority_baseline": "다수 클래스 Baseline",
}
FEATURE_KO = {
    "gyro_mag_std_left": "왼발 각속도 크기 표준편차",
    "gyro_mag_std_right": "오른발 각속도 크기 표준편차",
    "gyro_mag_energy_left": "왼발 각속도 에너지",
    "gyro_mag_energy_right": "오른발 각속도 에너지",
    "gyro_mag_variance_left": "왼발 각속도 분산",
    "gyro_mag_variance_right": "오른발 각속도 분산",
    "gyro_mag_rms_left": "왼발 각속도 RMS",
    "gyro_mag_rms_right": "오른발 각속도 RMS",
    "gyro_mag_mean_left": "왼발 각속도 평균",
    "gyro_mag_mean_right": "오른발 각속도 평균",
    "gyro_mag_max_left": "왼발 각속도 최댓값",
    "gyro_mag_max_right": "오른발 각속도 최댓값",
    "acc_mag_std_left": "왼발 가속도 크기 표준편차",
    "acc_mag_std_right": "오른발 가속도 크기 표준편차",
    "acc_mag_energy_left": "왼발 가속도 에너지",
    "acc_mag_energy_right": "오른발 가속도 에너지",
    "acc_mag_rms_left": "왼발 가속도 RMS",
    "acc_mag_rms_right": "오른발 가속도 RMS",
    "acc_mag_mean_left": "왼발 가속도 평균",
    "acc_mag_mean_right": "오른발 가속도 평균",
    "jerk_mag_mean_left": "왼발 Jerk 평균",
    "jerk_mag_mean_right": "오른발 Jerk 평균",
    "jerk_mag_std_left": "왼발 Jerk 표준편차",
    "jerk_mag_std_right": "오른발 Jerk 표준편차",
    "rotation_change_mean_left": "왼발 회전 변화량 평균",
    "rotation_change_mean_right": "오른발 회전 변화량 평균",
    "lr_accel_mean_abs_diff": "좌우 가속도 크기 차이",
    "lr_gyro_mean_abs_diff": "좌우 각속도 크기 차이",
    "peak_count_left": "왼발 각속도 피크 수",
    "peak_count_right": "오른발 각속도 피크 수",
    "peak_rate_total_hz": "양발 피크 발생률",
    "autocorr_max_left_gyro": "왼발 각속도 자기상관 최댓값",
    "autocorr_max_right_gyro": "오른발 각속도 자기상관 최댓값",
    "dominant_freq_left_hz": "왼발 주요 주파수",
    "dominant_freq_right_hz": "오른발 주요 주파수",
    "lr_accel_corr": "좌우 가속도 상관계수",
    "lr_gyro_corr": "좌우 각속도 상관계수",
}


def setup_plot() -> None:
    plt.rcParams["font.family"] = ["Apple SD Gothic Neo", "AppleGothic", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False


def plot_model_comparison(df: pd.DataFrame) -> None:
    df = df.copy()
    df["label"] = df["model"].map(lambda x: MODEL_LABELS.get(x, x))
    df = df.sort_values(["val_macro_f1", "val_balanced_accuracy"], ascending=[False, False])
    non_baseline = df[df["model"] != "majority_baseline"]
    fig, axes = plt.subplots(1, 2, figsize=(16, 7), gridspec_kw={"width_ratios": [1.15, 1]})
    x = np.arange(len(df))
    width = 0.26
    axes[0].bar(x - width, df["test_macro_f1"], width, label="Test Macro F1", color="#1f6b4f")
    axes[0].bar(x, df["test_balanced_accuracy"], width, label="Test Balanced Accuracy", color="#2e5d7a")
    axes[0].bar(x + width, df["test_accuracy"], width, label="Test Accuracy", color="#a55a0a")
    axes[0].set_ylim(0, 1.05)
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(df["label"], rotation=28, ha="right", fontsize=8)
    axes[0].set_ylabel("점수 (0~1)")
    axes[0].set_title("전체 모델 성능 비교 (Baseline 포함)")
    axes[0].grid(axis="y", alpha=0.25)
    axes[0].legend(fontsize=8, loc="lower right")

    x2 = np.arange(len(non_baseline))
    axes[1].bar(x2 - width, non_baseline["test_macro_f1"], width, label="Test Macro F1", color="#1f6b4f")
    axes[1].bar(x2, non_baseline["test_balanced_accuracy"], width, label="Test Balanced Accuracy", color="#2e5d7a")
    axes[1].bar(x2 + width, non_baseline["test_accuracy"], width, label="Test Accuracy", color="#a55a0a")
    lo = min(non_baseline[["test_macro_f1", "test_balanced_accuracy", "test_accuracy"]].min()) - 0.003
    axes[1].set_ylim(max(0, lo), 1.001)
    axes[1].set_xticks(x2)
    axes[1].set_xticklabels(non_baseline["label"], rotation=28, ha="right", fontsize=8)
    axes[1].set_ylabel("점수 (0~1, 확대)")
    axes[1].set_title("비-Baseline 모델 확대 비교")
    axes[1].grid(axis="y", alpha=0.25)
    axes[1].legend(fontsize=8, loc="lower right")
    for idx, row in enumerate(non_baseline.itertuples()):
        axes[1].text(idx, 1.0005, f"{row.test_macro_f1:.4f}", ha="center", va="bottom", fontsize=7, rotation=90)
    fig.suptitle("SIMUL 테스트 참여자(5명) 기준 모델별 성능 비교", fontsize=15)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(FIG_DIR / "06_model_comparison.png", dpi=170)
    plt.close(fig)


def plot_confusion_matrix(metrics: dict, model_label: str, path: Path) -> None:
    cm = np.array(metrics["confusion_matrix"]["matrix"])
    fig, ax = plt.subplots(figsize=(6.2, 5.2))
    cmap = LinearSegmentedColormap.from_list("care", ["#f4f1e8", "#e4f0e8", "#2e7d5b"])
    im = ax.imshow(cm, cmap=cmap)
    ax.set_xticks([0, 1])
    ax.set_yticks([0, 1])
    ax.set_xticklabels(["서 있기", "걷기"])
    ax.set_yticklabels(["서 있기", "걷기"])
    ax.set_xlabel("예측 라벨")
    ax.set_ylabel("실제 라벨")
    ax.set_title(f"최종 모델 혼동행렬 · {model_label}\nMacro F1 {metrics['macro_f1']:.4f} · Balanced Accuracy {metrics['balanced_accuracy']:.4f}", fontsize=11)
    total = cm.sum()
    for i in range(2):
        for j in range(2):
            ax.text(j, i, f"{cm[i, j]}\n({cm[i, j] / max(1, total) * 100:.2f}%)", ha="center", va="center", color="white" if cm[i, j] > cm.max() * 0.55 else "#1f2a24", fontsize=11, fontweight="bold")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label="윈도우 수")
    fig.tight_layout()
    fig.savefig(path, dpi=170)
    plt.close(fig)


def plot_feature_importance(importance: pd.DataFrame) -> None:
    top = importance.head(20).iloc[::-1]
    labels = [FEATURE_KO.get(name, name) for name in top["feature"]]
    fig, ax = plt.subplots(figsize=(10, 7.5))
    colors = ["#1f6b4f" if v >= 0 else "#a63a2a" for v in top["permutation_importance_mean"]]
    ax.barh(labels, top["permutation_importance_mean"], xerr=top["permutation_importance_std"], color=colors, alpha=0.9, capsize=2)
    ax.axvline(0, color="#637067", linewidth=0.8)
    ax.set_xlabel("Permutation Importance (Balanced Accuracy 감소량)")
    ax.set_title("최종 모델 주요 특징 중요도 (상위 20개, 검증 데이터)", fontsize=13)
    ax.grid(axis="x", alpha=0.25)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "07_feature_importance.png", dpi=170)
    plt.close(fig)


def plot_time_series(predictions: pd.DataFrame) -> None:
    target = predictions[(predictions["participant_id"] == 31) & (predictions["file"] == "awindaRecording_20230403143345.csv")].sort_values("start_time_sec")
    if target.empty:
        target = predictions.sort_values(["participant_id", "file", "start_time_sec"]).groupby(["participant_id", "file"]).filter(lambda g: True).head(300)
    t = target["start_time_sec"].to_numpy()
    true_code = (target["true_label_name"] == "walking").astype(int).to_numpy()
    pred_code = (target["pred_label_name"] == "walking").astype(int).to_numpy()
    prob = target["prob_walking"].to_numpy()
    fig, axes = plt.subplots(2, 1, figsize=(12, 6.5), sharex=True)
    axes[0].step(t, true_code, where="post", label="실제 라벨", color="#1f6b4f", linewidth=2)
    axes[0].step(t, pred_code + 0.03, where="post", label="예측 라벨", color="#2e5d7a", linewidth=1.3, alpha=0.85)
    axes[0].set_yticks([0, 1])
    axes[0].set_yticklabels(["서 있기", "걷기"])
    axes[0].set_ylabel("활동 라벨")
    axes[0].set_title("참여자 31 · 테스트 파일의 실제 라벨과 예측 라벨 (1초 이동 윈도우)")
    axes[0].legend(loc="upper right", fontsize=8)
    axes[0].grid(alpha=0.25)
    axes[1].plot(t, prob, color="#2e5d7a", linewidth=1.5, label="걷기 확률")
    axes[1].axhline(0.5, color="#7a857e", linestyle="--", linewidth=0.8, label="0.5 결정 경계")
    axes[1].axhline(0.7, color="#a55a0a", linestyle=":", linewidth=1.0, label="0.7 신뢰도 기준")
    wrong = target[~target["correct"]]
    if not wrong.empty:
        axes[1].scatter(wrong["start_time_sec"], wrong["prob_walking"], color="#a63a2a", s=35, zorder=5, label="오분류")
    axes[1].set_ylim(-0.05, 1.05)
    axes[1].set_xlabel("원본 파일 내 시간 (초)")
    axes[1].set_ylabel("걷기 예측 확률")
    axes[1].legend(loc="upper right", fontsize=8)
    axes[1].grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "08_time_series_true_vs_pred.png", dpi=170)
    plt.close(fig)


def plot_participant_performance(ml_participants: pd.DataFrame, dl_metrics: dict) -> None:
    ml = ml_participants.sort_values("participant_id")
    dl_participants = dl_metrics.get("per_participant_test", {})
    pids = [int(x) for x in ml["participant_id"]]
    ml_scores = [float(ml.loc[ml["participant_id"] == pid, "macro_f1"].iloc[0]) for pid in pids]
    dl_scores = [float(dl_participants.get(str(pid), {}).get("macro_f1", np.nan)) for pid in pids]
    x = np.arange(len(pids))
    width = 0.35
    fig, ax = plt.subplots(figsize=(10, 5.5))
    ax.bar(x - width / 2, ml_scores, width, label="Logistic Regression (선택 36특징)", color="#1f6b4f")
    ax.bar(x + width / 2, dl_scores, width, label="CNN-LSTM (ONNX 비교)", color="#2e5d7a")
    ax.set_xticks(x)
    ax.set_xticklabels([f"참여자 {pid}" for pid in pids])
    ax.set_ylim(0.95, 1.005)
    ax.set_ylabel("Macro F1")
    ax.set_title("테스트 참여자별 성능 비교 (Macro F1)", fontsize=13)
    ax.grid(axis="y", alpha=0.25)
    ax.legend(fontsize=8, loc="lower right")
    for i, (a, b) in enumerate(zip(ml_scores, dl_scores)):
        ax.text(i - width / 2, a + 0.0005, f"{a:.4f}", ha="center", va="bottom", fontsize=7)
        if not np.isnan(b):
            ax.text(i + width / 2, b + 0.0005, f"{b:.4f}", ha="center", va="bottom", fontsize=7)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "09_participant_performance.png", dpi=170)
    plt.close(fig)


def plot_feature_correlation(importance: pd.DataFrame) -> None:
    train = pd.read_csv(PROCESSED_DIR / "train_features.csv")
    top_features = importance["feature"].head(20).tolist()
    corr = train[top_features].corr().to_numpy()
    labels = [FEATURE_KO.get(name, name) for name in top_features]
    fig, ax = plt.subplots(figsize=(13, 11))
    cmap = LinearSegmentedColormap.from_list("corr", ["#2e5d7a", "#f4f1e8", "#a63a2a"])
    im = ax.imshow(corr, cmap=cmap, vmin=-1, vmax=1)
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)
    ax.set_yticklabels(labels, fontsize=7)
    ax.set_title("주요 특징 간 상관관계 히트맵 (학습 데이터, 상위 20개 특징)", fontsize=13)
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label="Pearson 상관계수")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "10_feature_correlation_heatmap.png", dpi=170)
    plt.close(fig)


def plot_training_curves() -> None:
    histories = {name: pd.read_csv(DL_EVAL_DIR / f"{name}_history.csv") for name in ("cnn1d", "cnn_lstm")}
    summaries = {name: json.loads((DL_EVAL_DIR / f"{name}_train_summary.json").read_text(encoding="utf-8")) for name in ("cnn1d", "cnn_lstm")}
    fig, axes = plt.subplots(2, 3, figsize=(15, 8))
    for row, name in enumerate(("cnn1d", "cnn_lstm")):
        hist = histories[name]
        best_epoch = summaries[name]["best_epoch"]
        for col, (metric, title, ylabel) in enumerate(
            [
                (("train_loss", "val_loss"), "Loss", "Cross Entropy Loss"),
                (("train_accuracy", "val_accuracy"), "Accuracy", "Accuracy"),
                (("train_macro_f1", "val_macro_f1"), "Macro F1", "Macro F1"),
            ]
        ):
            ax = axes[row, col]
            ax.plot(hist["epoch"], hist[metric[0]], marker="o", markersize=3, label="Train", color="#1f6b4f")
            ax.plot(hist["epoch"], hist[metric[1]], marker="s", markersize=3, label="Validation", color="#2e5d7a")
            ax.axvline(best_epoch, color="#a55a0a", linestyle="--", linewidth=1, label=f"Best epoch {best_epoch}")
            ax.set_title(f"{MODEL_LABELS[name]} · {title}", fontsize=11)
            ax.set_xlabel("Epoch")
            ax.set_ylabel(ylabel)
            ax.grid(alpha=0.25)
            ax.legend(fontsize=7)
        axes[row, 0].set_ylabel("Loss")
    fig.suptitle("딥러닝 학습 곡선 (Train/Validation, Early Stopping·LR 조정)", fontsize=14)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(FIG_DIR / "11_dl_training_curves.png", dpi=170)
    plt.close(fig)


def reconstruct_window(row: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    path = RAW_DATA / str(int(row["participant_id"])) / str(row["file"])
    cols = ["Timestamp", "Activity", "AccelX_1", "AccelY_1", "AccelZ_1", "GyroX_1", "GyroY_1", "GyroZ_1", "AccelX_2", "AccelY_2", "AccelZ_2", "GyroX_2", "GyroY_2", "GyroZ_2"]
    df = pd.read_csv(path, usecols=cols, skipinitialspace=True)
    ts = df["Timestamp"].to_numpy(dtype=float)
    activity = df["Activity"].to_numpy(dtype=int)
    start = 0
    chosen = None
    for idx in range(1, len(activity) + 1):
        if idx == len(activity) or activity[idx] != activity[start]:
            if float(ts[start]) <= float(row["start_time_sec"]) <= float(ts[idx - 1]) and int(activity[start]) in (0, 1):
                chosen = (start, idx, int(activity[start]))
                break
            start = idx
    if chosen is None:
        raise RuntimeError("오분류 윈도우의 원본 구간을 찾지 못했습니다.")
    s, e, code = chosen
    la, lg = preprocess_imu_stream(df[["AccelX_1", "AccelY_1", "AccelZ_1"]].to_numpy(dtype=float)[s:e], df[["GyroX_1", "GyroY_1", "GyroZ_1"]].to_numpy(dtype=float)[s:e])
    ra, rg = preprocess_imu_stream(df[["AccelX_2", "AccelY_2", "AccelZ_2"]].to_numpy(dtype=float)[s:e], df[["GyroX_2", "GyroY_2", "GyroZ_2"]].to_numpy(dtype=float)[s:e])
    offset = int(round((float(row["start_time_sec"]) - float(ts[s])) * 50.0))
    offset = max(0, min(offset, len(la) - 100))
    return la[offset : offset + 100], lg[offset : offset + 100], ra[offset : offset + 100], rg[offset : offset + 100]


def plot_misclassified_signal(predictions: pd.DataFrame) -> None:
    errors = predictions[~predictions["correct"]].sort_values("prob_walking", ascending=False)
    if errors.empty:
        return
    row = errors.iloc[0]
    la, lg, ra, rg = reconstruct_window(row)
    t = np.arange(100) / 50.0
    acc_l = np.linalg.norm(la, axis=1)
    acc_r = np.linalg.norm(ra, axis=1)
    gyro_l = np.linalg.norm(lg, axis=1)
    gyro_r = np.linalg.norm(rg, axis=1)
    fig, axes = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True)
    axes[0].plot(t, acc_l, label="왼발 가속도 크기", color="#1f6b4f")
    axes[0].plot(t, acc_r, label="오른발 가속도 크기", color="#a55a0a", alpha=0.85)
    axes[0].set_ylabel("가속도 크기 (m/s²)")
    axes[0].set_title(f"오분류 예시 · 참여자 {int(row['participant_id'])} · 실제 {row['true_label_name']} → 예측 {row['pred_label_name']} (걷기 확률 {row['prob_walking']:.3f})")
    axes[0].legend()
    axes[0].grid(alpha=0.25)
    axes[1].plot(t, gyro_l, label="왼발 각속도 크기", color="#2e5d7a")
    axes[1].plot(t, gyro_r, label="오른발 각속도 크기", color="#a63a2a", alpha=0.85)
    axes[1].set_xlabel("윈도우 내 시간 (초)")
    axes[1].set_ylabel("각속도 크기 (rad/s)")
    axes[1].legend()
    axes[1].grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "12_misclassified_signals.png", dpi=170)
    plt.close(fig)


def main() -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    setup_plot()
    comparison = pd.read_csv(EVAL_DIR / "all_models_comparison.csv")
    final_metrics = json.loads((EVAL_DIR / "final_metrics.json").read_text(encoding="utf-8"))
    selection = json.loads((EVAL_DIR / "final_selection.json").read_text(encoding="utf-8"))
    importance = pd.read_csv(EVAL_DIR / "feature_importance.csv")
    predictions = pd.read_csv(EVAL_DIR / "test_predictions.csv")
    participants = pd.read_csv(EVAL_DIR / "per_participant_test_metrics.csv")
    dl_cnn_lstm = json.loads((DL_EVAL_DIR / "cnn_lstm_metrics.json").read_text(encoding="utf-8"))

    plot_model_comparison(comparison)
    selected_label = MODEL_LABELS.get(selection["selected_model"], selection["selected_model"])
    plot_confusion_matrix(final_metrics["test"], selected_label, FIG_DIR / "06b_final_confusion_matrix.png")
    plot_feature_importance(importance)
    plot_time_series(predictions)
    plot_participant_performance(participants, dl_cnn_lstm)
    plot_feature_correlation(importance)
    plot_training_curves()
    plot_misclassified_signal(predictions)
    manifest = {
        "06_model_comparison.png": "ML+DL 모델별 테스트 성능 비교",
        "06b_final_confusion_matrix.png": "최종 선택 모델 혼동행렬",
        "07_feature_importance.png": "최종 모델 permutation importance 상위 20개",
        "08_time_series_true_vs_pred.png": "테스트 참여자 31 파일의 실제/예측 라벨 및 걷기 확률",
        "09_participant_performance.png": "테스트 참여자별 Macro F1 (최종 ML vs CNN-LSTM)",
        "10_feature_correlation_heatmap.png": "학습 데이터 주요 특징 상관관계 히트맵",
        "11_dl_training_curves.png": "1D-CNN·CNN-LSTM epoch별 loss/accuracy/Macro F1",
        "12_misclassified_signals.png": "최종 ML 모델 오분류 윈도우 원본 가속도·각속도 신호",
    }
    (EVAL_DIR / "figure_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"figures": [str(p) for p in sorted(FIG_DIR.glob("*.png"))], "manifest": manifest}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
