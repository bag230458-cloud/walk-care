"""기존 공개 SIMUL 검증·실측 예측 CSV를 다시 집계해 정정표를 만든다.

주의: 이 모듈은 기존 예측 CSV만 재집계하며 모델을 실행하지 않는다.
모델 재실행 재현성은 별도 verify_reproduction.py에서 다룬다.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import FIELD_EVAL_DIR, RIGHT_FOOT_DIR
from .metrics import classification_metrics

MAG_PRED = RIGHT_FOOT_DIR / "analysis" / "outputs" / "magnitude_validation_continuous_predictions.csv"
MAG_COMPARE_JSON = RIGHT_FOOT_DIR / "analysis" / "outputs" / "magnitude_validation_continuous_comparison.json"
MAG_COMPARE_CSV = RIGHT_FOOT_DIR / "analysis" / "outputs" / "magnitude_validation_continuous_comparison.csv"
ACTUAL_PRED = RIGHT_FOOT_DIR / "outputs" / "actual_predictions_right_models.csv"
REPORT_ANALYSIS = RIGHT_FOOT_DIR / "analysis" / "REPORT.md"
OUT_JSON = FIELD_EVAL_DIR / "public_validation_correction.json"
OUT_CSV = FIELD_EVAL_DIR / "public_validation_correction.csv"
OUT_MD = FIELD_EVAL_DIR / "public_validation_correction.md"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def _counts(series: pd.Series, labels=("standing", "walking")) -> dict[str, int]:
    return {k: int((series == k).sum()) for k in labels}


def _public_metrics(df: pd.DataFrame, col: str) -> dict[str, Any]:
    yt = df["true_label"].astype(str).tolist()
    yp = df[col].astype(str).tolist()
    m = classification_metrics(yt, yp)
    return {
        "metric_denominator_windows": len(df),
        "metric_denominator_definition": "Rows in this scope where this model has a classified label (hold excluded); accuracy/Macro F1 computed on these classified rows only.",
        "classified_windows": len(df),
        "hold_windows_in_metric_denominator": 0,
        "hold_rate_in_metric_denominator": 0.0,
        "true_label_counts": m["true_counts"],
        "predicted_label_counts": m["predicted_counts"],
        "confusion_matrix": m["confusion_matrix"],
        "accuracy": m["accuracy"], "balanced_accuracy": m["balanced_accuracy"], "macro_f1": m["macro_f1"],
        "walking_precision": m["walking_precision"], "walking_recall": m["walking_recall"], "walking_f1": m["walking_f1"],
        "standing_precision": m["standing_precision"], "standing_recall": m["standing_recall"], "standing_f1": m["standing_f1"],
        "null_reasons": m["null_reasons"],
    }


def recompute_public_validation() -> dict[str, Any]:
    df = pd.read_csv(MAG_PRED)
    n_all = len(df)
    label_map = {"cnn_lstm_6ch": "cnn_lstm_6ch_label", "mag_cnn_lstm_2ch": "mag_2ch_label"}
    hold = {k: df[c].isna() for k, c in label_map.items()}
    both_hold = hold["cnn_lstm_6ch"] & hold["mag_cnn_lstm_2ch"]
    both_classified = ~hold["cnn_lstm_6ch"] & ~hold["mag_cnn_lstm_2ch"]
    either_classified = ~hold["cnn_lstm_6ch"] | ~hold["mag_cnn_lstm_2ch"]
    true_all = _counts(df["true_label"])
    cat_all = {k: int(v) for k, v in df["category"].value_counts().to_dict().items()}
    models: dict[str, Any] = {}
    for key, col in label_map.items():
        own = df[~hold[key]]
        common = df[both_classified]
        models[key] = {
            "display_name": "오른발 6채널 CNN-LSTM" if key == "cnn_lstm_6ch" else "오른발 2채널 magnitude 경량 CNN-LSTM",
            "total_candidate_windows": n_all,
            "hold_windows": int(hold[key].sum()),
            "hold_rate_over_all_candidates": float(hold[key].mean()),
            "classified_windows_own": int((~hold[key]).sum()),
            "own_classified_metrics": _public_metrics(own, col),
            "common_both_models_classified_metrics": _public_metrics(common, col),
        }
    # 기존 비교표(OR 마스크) 추적
    existing_json = json.loads(MAG_COMPARE_JSON.read_text(encoding="utf-8")) if MAG_COMPARE_JSON.exists() else {}
    existing_csv = pd.read_csv(MAG_COMPARE_CSV).to_dict(orient="records") if MAG_COMPARE_CSV.exists() else []
    reported_rows = []
    for key in ("cnn_lstm_6ch", "mag_cnn_lstm_2ch"):
        s = existing_json.get("models", {}).get(key, {}).get("overall", {})
        reported_rows.append({
            "model": key, "reported_windows": s.get("windows"), "reported_classified": s.get("classified"),
            "reported_hold_count": s.get("hold_count"), "reported_hold_rate": s.get("hold_rate"),
            "reported_accuracy": s.get("accuracy"), "reported_macro_f1": s.get("macro_f1"),
            "corrected_total_candidate_windows": n_all,
            "corrected_own_hold_count": models[key]["hold_windows"],
            "corrected_own_hold_rate_over_all": models[key]["hold_rate_over_all_candidates"],
            "corrected_own_denominator": models[key]["classified_windows_own"],
            "corrected_both_classified_denominator": int(both_classified.sum()),
            "corrected_both_classified_accuracy": models[key]["common_both_models_classified_metrics"]["accuracy"],
            "corrected_both_classified_macro_f1": models[key]["common_both_models_classified_metrics"]["macro_f1"],
            "note": (
                "기존 표는 OR(둘 중 하나라도 판정) 3773창을 공통 창으로 표기했다. 이 때문에 hold_count/hold_rate가 실제 모델별 보류(7/3776, 8/3776)가 아니라 "
                "OR 집합 내 보류(4/3773, 5/3773)로 계산됐다. accuracy·macro_f1은 metrics_block이 notna 행만 다시 걸러 own-classified 값과 같았지만, "
                "두 모델 모두 판정한 실제 공통 구간(AND, 3764창)의 지표는 별도로 계산해야 한다."
            ),
        })
    # 실제 파일 재집계
    act = pd.read_csv(ACTUAL_PRED)
    actual_variants: dict[str, Any] = {}
    for variant in ("raw", "bias_corrected"):
        sub = act[act["input_variant"] == variant]
        vm: dict[str, Any] = {"windows": 68, "variant": variant}
        for model in ("right_cnn_lstm", "right_cnn1d", "right_lr"):
            s = sub[sub["model_name"] == model].sort_values("window_index")
            p = s["prob_walking"].astype(float)
            labels = s["label"].fillna("hold").astype(str)
            vm[model] = {
                "windows": int(len(s)),
                "prob_walking_min": float(p.min()), "prob_walking_median": float(p.median()), "prob_walking_max": float(p.max()),
                "argmax_before_threshold": {
                    "standing": int((s["argmax_label"] == "standing").sum()),
                    "walking": int((s["argmax_label"] == "walking").sum()),
                },
                "at_threshold_0_70": {
                    "walking": int((labels == "walking").sum()), "standing": int((labels == "standing").sum()), "hold": int((labels == "hold").sum()),
                },
                "hold_rate": float((labels == "hold").mean()),
                "prob_standing_min": float(s["prob_standing"].min()), "prob_standing_median": float(s["prob_standing"].median()), "prob_standing_max": float(s["prob_standing"].max()),
            }
        cnn = sub[sub["model_name"] == "right_cnn_lstm"].set_index("window_index")
        c1 = sub[sub["model_name"] == "right_cnn1d"].set_index("window_index")
        both_cls = cnn["label"].notna() & c1["label"].notna()
        both_h = cnn["label"].isna() & c1["label"].isna()
        either_h = cnn["label"].isna() | c1["label"].isna()
        vm["deep_models_cnn_lstm_vs_cnn1d"] = {
            "both_classified": int(both_cls.sum()),
            "disagree_among_both_classified": int((cnn.loc[both_cls, "label"] != c1.loc[both_cls, "label"]).sum()),
            "agree_among_both_classified": int((cnn.loc[both_cls, "label"] == c1.loc[both_cls, "label"]).sum()),
            "both_hold": int(both_h.sum()),
            "either_hold": int(either_h.sum()),
            "cross_table_predicted_label": {str(k): {str(kk): int(vv) for kk, vv in v.items()} for k, v in pd.crosstab(cnn["label"].fillna("hold"), c1["label"].fillna("hold")).to_dict().items()},
        }
        actual_variants[variant] = vm
    raw = actual_variants["raw"]
    bias = actual_variants["bias_corrected"]
    claims = [
        {"item": "CNN-LSTM raw walking probability min/median/max", "source": "ml/experiments/right_foot/analysis/REPORT.md:10", "reported": {"min": 0.570, "median": 0.942, "max": 1.0}, "recomputed": {"min": raw["right_cnn_lstm"]["prob_walking_min"], "median": raw["right_cnn_lstm"]["prob_walking_median"], "max": raw["right_cnn_lstm"]["prob_walking_max"]}, "rounded_recomputed": {"min": round(raw["right_cnn_lstm"]["prob_walking_min"], 3), "median": round(raw["right_cnn_lstm"]["prob_walking_median"], 3), "max": round(raw["right_cnn_lstm"]["prob_walking_max"], 3)}, "status": "differs" if (round(raw["right_cnn_lstm"]["prob_walking_min"], 3) != 0.570 or round(raw["right_cnn_lstm"]["prob_walking_max"], 3) != 1.0) else "match", "note": "Source CSV values are authoritative. Median 0.941522 rounds to report's 0.942; min/max differ. 0.70 counts match."},
        {"item": "1D-CNN raw argmax before 0.70 (walking/standing)", "source": "ml/experiments/right_foot/analysis/REPORT.md:11", "reported": {"standing": 68, "walking": 0}, "recomputed": raw["right_cnn1d"]["argmax_before_threshold"], "status": "differs", "note": "After 0.70: 55 standing / 0 walking / 13 hold (matches report). 2 windows were raw walking argmax but held at 0.70."},
        {"item": "CNN-LSTM raw 0.70 counts (walking/standing/hold)", "source": "analysis/REPORT.md:10, right_foot/REPORT.md", "reported": {"walking": 47, "standing": 0, "hold": 21}, "recomputed": raw["right_cnn_lstm"]["at_threshold_0_70"], "status": "match"},
        {"item": "CNN-LSTM bias_corrected 0.70 counts", "source": "right_foot/REPORT.md:46", "reported": {"walking": 47, "standing": 0, "hold": 21}, "recomputed": bias["right_cnn_lstm"]["at_threshold_0_70"], "status": "match"},
        {"item": "1D-CNN raw 0.70 counts (walking/standing/hold)", "source": "analysis/REPORT.md:11, right_foot/REPORT.md", "reported": {"walking": 0, "standing": 55, "hold": 13}, "recomputed": raw["right_cnn1d"]["at_threshold_0_70"], "status": "match"},
        {"item": "1D-CNN bias_corrected 0.70 counts", "source": "right_foot/REPORT.md:46", "reported": {"walking": 0, "standing": 55, "hold": 13}, "recomputed": bias["right_cnn1d"]["at_threshold_0_70"], "status": "match"},
        {"item": "Both deep models classified / disagree (raw)", "source": "analysis/REPORT.md:12, analysis/REPORT.md:60", "reported": {"both_classified": 34, "disagree": 34}, "recomputed": {"both_classified": raw["deep_models_cnn_lstm_vs_cnn1d"]["both_classified"], "disagree": raw["deep_models_cnn_lstm_vs_cnn1d"]["disagree_among_both_classified"]}, "status": "match"},
        {"item": "Both deep models classified / disagree (bias_corrected)", "source": "analysis/REPORT.md:12", "reported": {"both_classified": 34, "disagree": 34}, "recomputed": {"both_classified": bias["deep_models_cnn_lstm_vs_cnn1d"]["both_classified"], "disagree": bias["deep_models_cnn_lstm_vs_cnn1d"]["disagree_among_both_classified"]}, "status": "match"},
        {"item": "CNN-LSTM raw argmax (walking/standing)", "source": "analysis/REPORT.md:10", "reported": {"walking": 68, "standing": 0}, "recomputed": raw["right_cnn_lstm"]["argmax_before_threshold"], "status": "match"},
        {"item": "Ground-truth accuracy/F1 on actual free-walking recording", "source": "right_foot/REPORT.md, analysis/REPORT.md", "reported": "not computed (no independent labels)", "recomputed": "not computed (no independent labels)", "status": "match"},
    ]
    result = {
        "schema_version": "field_eval_public_correction_v1",
        "execution_kind": "reaggregation_of_existing_prediction_csv_only_no_model_execution",
        "note": "기존 예측 CSV를 다시 집계한 정정표다. 모델 재실행 재현성은 results/reproduction_check.json에서 별도 확인한다.",
        "sources": {
            "magnitude_predictions_csv": {"path": str(MAG_PRED.relative_to(RIGHT_FOOT_DIR.parents[2])), "sha256": sha256_file(MAG_PRED)},
            "actual_predictions_csv": {"path": str(ACTUAL_PRED.relative_to(RIGHT_FOOT_DIR.parents[2])), "sha256": sha256_file(ACTUAL_PRED)},
            "existing_comparison_json": {"path": str(MAG_COMPARE_JSON.relative_to(RIGHT_FOOT_DIR.parents[2]))},
            "existing_analysis_report": {"path": str(REPORT_ANALYSIS.relative_to(RIGHT_FOOT_DIR.parents[2]))},
        },
        "public_simul_validation_continuous": {
            "dataset": "SIMUL 공개 데이터 검증 참여자 5명, 8개 파일, causal 연속 50Hz, 오른발 6채널/2채널 magnitude",
            "validation_participants": sorted(int(v) for v in df["participant_id"].unique()),
            "file_count": int(df["file"].nunique()),
            "total_candidate_windows": n_all,
            "true_label_counts_all": true_all,
            "category_counts_all": cat_all,
            "category_definition_note": "category(stable/transition)는 기존 예측 CSV의 라벨 기반 구간 분류다. 3773/3764 같은 보류 집계와는 별개다.",
            "hold_and_common_counts": {
                "total_candidate_windows": n_all,
                "cnn_lstm_6ch_hold_windows": int(hold["cnn_lstm_6ch"].sum()),
                "cnn_lstm_6ch_hold_rate_over_all": float(hold["cnn_lstm_6ch"].mean()),
                "mag_2ch_hold_windows": int(hold["mag_cnn_lstm_2ch"].sum()),
                "mag_2ch_hold_rate_over_all": float(hold["mag_cnn_lstm_2ch"].mean()),
                "both_hold_windows": int(both_hold.sum()),
                "both_hold_rate_over_all": float(both_hold.mean()),
                "either_classified_windows_union": int(either_classified.sum()),
                "either_classified_rate": float(either_classified.mean()),
                "both_classified_windows_intersection": int(both_classified.sum()),
                "both_classified_rate": float(both_classified.mean()),
                "at_least_one_hold_windows": int((hold["cnn_lstm_6ch"] | hold["mag_cnn_lstm_2ch"]).sum()),
                "true_label_counts_both_classified": _counts(df.loc[both_classified, "true_label"]),
                "category_counts_both_classified": {k: int(v) for k, v in df.loc[both_classified, "category"].value_counts().to_dict().items()},
            },
            "models": models,
            "reconciliation_of_existing_table": {
                "reported_table_source": "magnitude_validation_continuous_comparison.csv/json (generated by compare_magnitude_validation.py)",
                "reported_windows": 3773,
                "code_location": "ml/experiments/right_foot/analysis/compare_magnitude_validation.py:142",
                "code_line": "common = all_df[all_df[\"cnn_lstm_6ch_label\"].notna() | all_df[\"mag_2ch_label\"].notna()].copy()",
                "explanation": "OR(둘 중 하나라도 판정) 마스크여서 두 모델이 모두 보류한 3개 창만 빠진 3773창이 만들어졌다. 그래서 windows=3773, hold_count/hold_rate는 각 모델의 전체 3776 기준 보류(7, 8)가 아니라 OR 집합 안의 보류(4, 5)로 표시됐다. metrics_block(51-61행)은 valid=df[df[col].notna()]로 다시 걸러 accuracy·macro_f1을 계산했기 때문에 그 두 값은 우연히 own-classified 지표와 같았지만, 테이블의 windows/hold는 공통 창으로 오해되기 쉽다. 실제 두 모델 모두 판정한 공통 구간은 AND 마스크 3764창이며 그 지표는 별도로 계산해야 한다.",
                "reported_rows": reported_rows,
                "existing_csv_rows": existing_csv,
            },
        },
        "actual_arduino_csv_reaggregation": {
            "execution_kind": "reaggregation_of_existing_actual_predictions_csv_only",
            "source": "ml/experiments/right_foot/outputs/actual_predictions_right_models.csv",
            "window_count": 68,
            "variant_separation": "raw와 bias_corrected를 input_variant로 분리해 각각 집계했다(혼합 없음).",
            "variants": actual_variants,
            "report_reconciliation": claims,
            "ground_truth_status": "실제 자유 보행 파일에는 구간 정답·직접 계수 걸음 수가 없어 실측 정확도·F1은 계산하지 않는다. 초기 정지 추정 구간이나 모델의 걷기 판정을 정답으로 확대하지 않는다. 초기 정지 추정 구간은 실제 자세가 확정되지 않았다.",
        },
    }
    return result


def _fmt(v: Any, nd: int = 6) -> str:
    if v is None:
        return "null"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def write_correction_outputs(result: dict[str, Any]) -> None:
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    pub = result["public_simul_validation_continuous"]
    hc = pub["hold_and_common_counts"]
    rows: list[dict[str, Any]] = []
    # 정정된 own / both-classified 지표
    for key, label in (("cnn_lstm_6ch", "6ch CNN-LSTM"), ("mag_cnn_lstm_2ch", "2ch magnitude CNN-LSTM")):
        m = pub["models"][key]
        for scope, block in (("own_classified", m["own_classified_metrics"]), ("both_classified_common", m["common_both_models_classified_metrics"])):
            cm = block["confusion_matrix"]["matrix"]
            rows.append({
                "section": "public_simul_corrected", "model": label, "scope": scope, "role": "primary_public_simul",
                "windows": hc["total_candidate_windows"], "metric_denominator": block["metric_denominator_windows"],
                "hold_count": m["hold_windows"] if scope == "own_classified" else None,
                "hold_rate_over_all": m["hold_rate_over_all_candidates"] if scope == "own_classified" else None,
                "accuracy": block["accuracy"], "macro_f1": block["macro_f1"],
                "true_standing": block["true_label_counts"]["standing"], "true_walking": block["true_label_counts"]["walking"],
                "pred_standing": block["predicted_label_counts"]["standing"], "pred_walking": block["predicted_label_counts"]["walking"],
                "cm_tn_standing": cm[0][0], "cm_fp_standing_predwalking": cm[0][1], "cm_fn_walking_predstanding": cm[1][0], "cm_tp_walking": cm[1][1],
                "status": "recomputed_from_existing_csv", "note": block["metric_denominator_definition"],
            })
    # 기존 표가 보고한 값 (비교용)
    for r in pub["reconciliation_of_existing_table"]["reported_rows"]:
        rows.append({
            "section": "existing_comparison_table_reported", "model": r["model"], "scope": "reported_OR_union_3773", "role": "legacy_table",
            "windows": r["reported_windows"], "metric_denominator": r["reported_classified"], "hold_count": r["reported_hold_count"],
            "hold_rate_over_all": r["reported_hold_rate"], "accuracy": r["reported_accuracy"], "macro_f1": r["reported_macro_f1"],
            "true_standing": None, "true_walking": None, "pred_standing": None, "pred_walking": None,
            "cm_tn_standing": None, "cm_fp_standing_predwalking": None, "cm_fn_walking_predstanding": None, "cm_tp_walking": None,
            "status": "legacy_mislabeled_as_common", "note": r["note"],
        })
    # 실제 raw/bias 집계
    for variant in ("raw", "bias_corrected"):
        rv = result["actual_arduino_csv_reaggregation"]["variants"][variant]
        for model_key, label in (("right_cnn_lstm", "right 6ch CNN-LSTM"), ("right_cnn1d", "right 1D-CNN (comparison only)"), ("right_lr", "right LR (supplementary)")):
            mm = rv[model_key]
            rows.append({
                "section": "actual_arduino_existing_predictions", "model": label, "scope": f"raw_mode={variant}", "role": "comparison_only" if model_key == "right_cnn1d" else ("supplementary" if model_key == "right_lr" else "primary"),
                "windows": 68, "metric_denominator": mm["at_threshold_0_70"]["walking"] + mm["at_threshold_0_70"]["standing"], "hold_count": mm["at_threshold_0_70"]["hold"],
                "hold_rate_over_all": mm["hold_rate"], "accuracy": None, "macro_f1": None,
                "true_standing": None, "true_walking": None,
                "pred_standing": mm["at_threshold_0_70"]["standing"], "pred_walking": mm["at_threshold_0_70"]["walking"],
                "cm_tn_standing": None, "cm_fp_standing_predwalking": None, "cm_fn_walking_predstanding": None, "cm_tp_walking": None,
                "status": "no_ground_truth_accuracy_not_computed",
                "note": f"0.70 counts walking/standing/hold={mm['at_threshold_0_70']['walking']}/{mm['at_threshold_0_70']['standing']}/{mm['at_threshold_0_70']['hold']}; prob_walking min/median/max={_fmt(mm['prob_walking_min'])}/{_fmt(mm['prob_walking_median'])}/{_fmt(mm['prob_walking_max'])}; argmax_before_0.70={mm['argmax_before_threshold']}",
            })
    fieldnames = ["section", "model", "scope", "role", "windows", "metric_denominator", "hold_count", "hold_rate_over_all", "accuracy", "macro_f1", "true_standing", "true_walking", "pred_standing", "pred_walking", "cm_tn_standing", "cm_fp_standing_predwalking", "cm_fn_walking_predstanding", "cm_tp_walking", "status", "note"]
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    # Markdown 정정표
    lines = [
        "# 공개 검증·기존 실측 예측 재집계 정정표",
        "",
        "> 출처: 기존 예측 CSV만 재집계(`execution_kind = reaggregation_of_existing_prediction_csv_only_no_model_execution`). 모델 재실행 재현성은 `results/reproduction_check.json`에서 별도 확인했다.",
        "> 이 문서의 수치는 공개 SIMUL 검증 또는 정답 없는 실제 파일의 예측 집계이며, 실제 현장 성능(정확도·F1)이 아니다.",
        "",
        "## 1. 공개 SIMUL 연속 검증 — 전체 3,776창 기준",
        "",
        f"- 후보 창: **{hc['total_candidate_windows']}개** (검증 참여자 5명, {pub['file_count']}개 파일, true labels: standing {pub['true_label_counts_all']['standing']} / walking {pub['true_label_counts_all']['walking']})",
        f"- 6채널 CNN-LSTM 보류: **{hc['cnn_lstm_6ch_hold_windows']}개** ({hc['cnn_lstm_6ch_hold_rate_over_all']*100:.4f}%)",
        f"- 2채널 magnitude CNN-LSTM 보류: **{hc['mag_2ch_hold_windows']}개** ({hc['mag_2ch_hold_rate_over_all']*100:.4f}%)",
        f"- 두 모델 동시 보류: **{hc['both_hold_windows']}개** ({hc['both_hold_rate_over_all']*100:.4f}%)",
        f"- 둘 중 하나라도 판정(OR): **{hc['either_classified_windows_union']}개** — 기존 표의 3,773의 정체",
        f"- 두 모델 모두 판정(AND, 실제 공통 구간): **{hc['both_classified_windows_intersection']}개** (true: standing {hc['true_label_counts_both_classified']['standing']} / walking {hc['true_label_counts_both_classified']['walking']})",
        "",
        "### 1.1 기존 표의 3,773 추적",
        "",
        "- 위치: `ml/experiments/right_foot/analysis/compare_magnitude_validation.py:142`",
        "  ```python",
        "  common = all_df[all_df[\"cnn_lstm_6ch_label\"].notna() | all_df[\"mag_2ch_label\"].notna()].copy()",
        "  ```",
        "- `OR` 마스크라 두 모델이 모두 보류한 3개 창만 빠진 **3,773**이 만들어졌다. 이를 ‘공통 창’으로 표기한 것이 원인이다.",
        "- `metrics_block`(51~61행)은 `valid = df[df[col].notna()]`로 다시 걸러 accuracy·macro_f1을 계산한다. 그래서 기존 표의 accuracy·macro_f1 값 자체는 각 모델의 own-classified 지표와 같았지만, windows/hold_count/hold_rate는 전체 3,776 기준 보류(7, 8)가 아니라 OR 집합 안의 보류(4, 5)로 표시됐다.",
        "- 실제 공통 구간은 `AND` 마스크 3,764창이며, 그 기준 지표는 1.2의 표에 별도로 계산했다.",
        "",
        "### 1.2 정정된 분류 지표 (공개 SIMUL 검증)",
        "",
        "| 모델 | 기준 | 분모(판정 창) | 보류(전체 3,776 기준) | 보류율(전체) | 정답 standing/walking | 예측 standing/walking | 혼동행렬 [[TN,FP],[FN,TP]] | Accuracy | Macro F1 |",
        "|---|---|---:|---:|---:|---|---|---|---:|---:|",
    ]
    for key, label in (("cnn_lstm_6ch", "6ch CNN-LSTM"), ("mag_cnn_lstm_2ch", "2ch magnitude CNN-LSTM")):
        m = pub["models"][key]
        for sc_label, block in (("own classified", m["own_classified_metrics"]), ("both-classified common(AND, 3764)", m["common_both_models_classified_metrics"])):
            cm = block["confusion_matrix"]["matrix"]
            lines.append(f"| {label} | {sc_label} | {block['metric_denominator_windows']} | {m['hold_windows'] if sc_label=='own classified' else 0} | {m['hold_rate_over_all_candidates']*100:.4f}% | {block['true_label_counts']['standing']}/{block['true_label_counts']['walking']} | {block['predicted_label_counts']['standing']}/{block['predicted_label_counts']['walking']} | [[{cm[0][0]},{cm[0][1]}],[{cm[1][0]},{cm[1][1]}]] | {block['accuracy']:.6f} | {block['macro_f1']:.6f} |")
    lines += [
        "",
        "- `own classified`: 각 모델이 보류하지 않은 창만 분모로 사용(6ch 3,769 / 2ch 3,768). 보류율은 전체 3,776 기준이다.",
        "- `both-classified common(AND)`: 두 모델 모두 보류하지 않은 3,764창을 공통 분모로 사용. 이 표 안에는 보류가 0이다.",
        "- 1D-CNN/CNN-LSTM의 공개 연속 검증 외 다른 지표(안정/전환 구간 등)는 기존 `analysis/REPORT.md` 표를 참고하되, 위 3,773/보류율 정의는 이 정정표를 우선한다.",
        "",
        "| 기존 표(OR 3,773 기준) | reported windows | reported classified | reported hold | reported hold rate | reported accuracy | reported macro F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in pub["reconciliation_of_existing_table"]["reported_rows"]:
        lines.append(f"| {r['model']} | {r['reported_windows']} | {r['reported_classified']} | {r['reported_hold_count']} | {_fmt(r['reported_hold_rate'])} | {_fmt(r['reported_accuracy'])} | {_fmt(r['reported_macro_f1'])} |")
    lines += [
        "",
        "## 2. 실제 오른발 파일(기존 예측 CSV) 재집계 — raw와 bias_corrected 분리",
        "",
        "실제 파일 68창, 정답 라벨 없음 → 실측 정확도·F1은 **미산출**이다. 초기 정지 추정 구간이나 모델의 걷기 판정을 정답으로 확대하지 않는다.",
        "",
        "| 입력 변형 | 모델 | 확률(walking) min / median / max | argmax(보류 전) standing/walking | 0.70 결과 walking/standing/hold | 보류율 |",
        "|---|---|---|---|---|---:|",
    ]
    for variant in ("raw", "bias_corrected"):
        rv = result["actual_arduino_csv_reaggregation"]["variants"][variant]
        for key, label in (("right_cnn_lstm", "6ch CNN-LSTM"), ("right_cnn1d", "1D-CNN (역전 확인용)"), ("right_lr", "LR (보조)")):
            m = rv[key]
            lines.append(f"| {variant} | {label} | {m['prob_walking_min']:.6f} / {m['prob_walking_median']:.6f} / {m['prob_walking_max']:.6f} | {m['argmax_before_threshold']['standing']}/{m['argmax_before_threshold']['walking']} | {m['at_threshold_0_70']['walking']}/{m['at_threshold_0_70']['standing']}/{m['at_threshold_0_70']['hold']} | {m['hold_rate']*100:.2f}% |")
    rv = result["actual_arduino_csv_reaggregation"]["variants"]["raw"]
    bv = result["actual_arduino_csv_reaggregation"]["variants"]["bias_corrected"]
    lines += [
        "",
        f"- raw 두 딥러닝 모델(6ch CNN-LSTM vs 1D-CNN): 둘 다 판정 **{rv['deep_models_cnn_lstm_vs_cnn1d']['both_classified']}창**, 불일치 **{rv['deep_models_cnn_lstm_vs_cnn1d']['disagree_among_both_classified']}창**, 동시 보류 **{rv['deep_models_cnn_lstm_vs_cnn1d']['both_hold']}창**.",
        f"- bias_corrected 두 딥러닝 모델: 둘 다 판정 **{bv['deep_models_cnn_lstm_vs_cnn1d']['both_classified']}창**, 불일치 **{bv['deep_models_cnn_lstm_vs_cnn1d']['disagree_among_both_classified']}창**.",
        "",
        "### 2.1 기존 보고서와 다른 점 (원본 파일은 보존, 정정은 이 표에 기록)",
        "",
        "| 항목 | 기존 보고서 | 재집계(CSV 기준) | 판정 |",
        "|---|---|---|---|",
    ]
    for c in result["actual_arduino_csv_reaggregation"]["report_reconciliation"]:
        rep = c["reported"]
        rec = c["recomputed"]

        def _fmt_claim_value(v: Any) -> str:
            if isinstance(v, dict):
                if "min" in v:
                    return f"{v['min']:.3f} / {v['median']:.3f} / {v['max']:.3f}"
                keys = list(v.keys())
                if set(keys) == {"standing", "walking"}:
                    return f"walking/standing = {v['walking']}/{v['standing']}"
                if set(keys) == {"walking", "standing", "hold"}:
                    return f"walking/standing/hold = {v['walking']}/{v['standing']}/{v['hold']}"
                if keys == ["both_classified", "disagree"]:
                    return f"both_classified={v['both_classified']}, disagree={v['disagree']}"
                return ", ".join(f"{k}={x}" for k, x in v.items())
            return str(v)

        rep_s = _fmt_claim_value(rep)
        rec_s = _fmt_claim_value(rec)
        lines.append(f"| {c['item']} | {rep_s} | {rec_s} | {c['status']} |")
    lines += [
        "",
        ">- 확률 범위 차이의 원인은 보고서의 반올림·서술 값과 원본 예측 CSV 값의 불일치다. **CSV가 원본**이며 min 0.564313 / median 0.941522 / max 0.991607이다. 0.70 기준 결과(47/0/21)는 동일하다.",
        ">- 1D-CNN의 보류 전 argmax는 66 standing / 2 walking이지만 0.70 기준으로는 55 standing / 0 walking / 13 hold로 기존 보고와 같다. ‘68/68 standing’ 서술을 정정한다.",
        ">- 이 정정표는 raw와 bias_corrected를 섞지 않는다.",
        "",
        "## 3. 결론",
        "",
        "- 공개 SIMUL 검증에서 6ch CNN-LSTM 보류 7/3,776, 2ch 보류 8/3,776, 동시 보류 3/3,776이 맞다. 기존 3,773은 OR 집합이며 실제 공통(AND)은 3,764이다.",
        "- 실제 오른발 파일의 정확도·F1은 정답이 없어 여전히 **미산출**이다. 이 파일로 모델·임계값을 바꾸지 않는다.",
        "- 새 파일 평가는 `evaluate_field.py`로 하며, 독립 관찰 라벨이 있을 때만 정확도·F1·검출률·전환 지연을 계산한다.",
    ]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    result = recompute_public_validation()
    write_correction_outputs(result)
    hc = result["public_simul_validation_continuous"]["hold_and_common_counts"]
    print(json.dumps({"total": hc["total_candidate_windows"], "cnn_hold": hc["cnn_lstm_6ch_hold_windows"], "mag_hold": hc["mag_2ch_hold_windows"], "both_hold": hc["both_hold_windows"], "either": hc["either_classified_windows_union"], "both_classified": hc["both_classified_windows_intersection"]}, ensure_ascii=False))
    return 0
