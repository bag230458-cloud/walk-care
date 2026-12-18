#!/usr/bin/env python3
"""실제 왼발/오른발 CSV를 입력받아 동기화·품질 점검·균형 분석·한글 그래프까지 자동 실행한다.

예:
  .venv/bin/python ml/experiments/balance_stability/run_csv_analysis.py \
    --left-csv /path/left.csv --right-csv /path/right.csv --out-dir /path/out
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

MODULE_DIR = Path(__file__).resolve().parent
if str(MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE_DIR))

from balance_features import analyze_balance, DEFAULT_CONFIG  # noqa: E402
from csv_loader import load_foot_csv, parsed_to_foot, synchronize_feet  # noqa: E402
from summary_utils import build_summary  # noqa: E402
from visualize_balance import generate_all_figures  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
OUT_ROOT = MODULE_DIR / "outputs" / "csv_analysis"


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _normalized_npz_payload(t_ms: np.ndarray, feet: dict[str, Any]) -> dict[str, np.ndarray]:
    payload: dict[str, np.ndarray] = {"t_ms": t_ms.astype(np.float64)}
    for side in ("left", "right"):
        foot = feet.get(side)
        if foot is None:
            continue
        for part in ("heel", "ball"):
            if foot.get(part) is not None:
                payload[f"{side}_{part}_adc"] = np.asarray(foot[part], dtype=np.float64)
        if foot.get("gyro") is not None:
            payload[f"{side}_gyro_rad_s"] = np.asarray(foot["gyro"], dtype=np.float64)
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="좌/우 발 CSV를 동기화해 독립 보행 균형·안정성 분석을 실행한다.")
    parser.add_argument("--left-csv", default=None, help="왼발 CSV 경로")
    parser.add_argument("--right-csv", default=None, help="오른발 CSV 경로")
    parser.add_argument("--out-dir", default=None, help="출력 디렉터리(기본: outputs/csv_analysis/<파일명 조합>)")
    parser.add_argument("--participant-id", default=None, help="가명 참가자 ID(선택)")
    parser.add_argument("--source-label", default=None, help="결과 source 라벨(선택)")
    parser.add_argument("--left-offset-ms", type=float, default=0.0, help="왼발 timestamp에 더할 명시적 offset(ms)")
    parser.add_argument("--right-offset-ms", type=float, default=0.0, help="오른발 timestamp에 더할 명시적 offset(ms)")
    parser.add_argument("--sync-tolerance-ms", type=float, default=None, help="공통 그리드에 샘플을 배치할 최대 시간 오차(ms, 기본 0.4×grid step)")
    parser.add_argument("--gyro-units", choices=("auto", "raw_lsb_8g_500dps", "rad_s"), default="auto",
                        help="자이로 입력 단위. auto는 헤더 접미사로 추론하고 plain gx/gy/gz는 현재 펌웨어 raw LSB로 간주")
    return parser


def run_analysis(args: argparse.Namespace) -> dict[str, Any]:
    if not args.left_csv and not args.right_csv:
        raise ValueError("--left-csv 또는 --right-csv 중 하나 이상이 필요합니다.")
    cfg = DEFAULT_CONFIG
    parsed: dict[str, dict[str, Any]] = {}
    if args.left_csv:
        parsed["left"] = load_foot_csv(args.left_csv, "left", cfg=cfg, gyro_units=args.gyro_units)
    if args.right_csv:
        parsed["right"] = load_foot_csv(args.right_csv, "right", cfg=cfg, gyro_units=args.gyro_units)

    feet_for_analysis: dict[str, Any] = {}
    sync_qc: dict[str, Any]
    if "left" in parsed and "right" in parsed:
        sync = synchronize_feet(
            parsed["left"], parsed["right"],
            left_offset_ms=float(args.left_offset_ms), right_offset_ms=float(args.right_offset_ms),
            tolerance_ms=args.sync_tolerance_ms, cfg=cfg,
        )
        sync_qc = sync["time_sync"]
        if sync.get("t_ms") is None:
            raise ValueError(f"양발 시간 동기화 실패: {sync_qc.get('status')} ({sync_qc.get('reason')})")
        t_ms = sync["t_ms"]
        feet_for_analysis = {"left": sync["left"], "right": sync["right"]}
        side_quality_issues = sync["side_quality_issues"]
        sync_status = sync["status"]
    else:
        side = "left" if "left" in parsed else "right"
        item = parsed[side]
        t_ms = item["t_ms"]
        feet_for_analysis = {side: parsed_to_foot(item)}
        side_quality_issues = {side: list(item["quality_issues"])}
        sync_status = "single_side_only_no_bilateral_sync"
        sync_qc = {
            "status": sync_status,
            "note": "한쪽 발 CSV만 입력되어 양발 시간 동기화·좌우 비율은 계산하지 않는다.",
            "single_side": side,
            "rag_gate_reasons": [],
        }

    source_label = args.source_label or "+".join(parsed[s]["qc"]["file_name"] for s in ("left", "right") if s in parsed)
    ingest_reasons = _dedupe([
        *side_quality_issues.get("left", []),
        *side_quality_issues.get("right", []),
        *list(sync_qc.get("rag_gate_reasons") or []),
    ])
    analysis = analyze_balance(
        t_ms,
        right=feet_for_analysis.get("right"),
        left=feet_for_analysis.get("left"),
        source=source_label,
        config=cfg,
        participant_id=args.participant_id,
        side_quality_issues=side_quality_issues,
        session_quality_issues=ingest_reasons,
    )
    ingest_qc = {
        "schema_version": "balance_csv_ingest_qc_v1",
        "files": {side: parsed[side]["qc"] for side in ("left", "right") if side in parsed},
        "time_sync": sync_qc,
        "sync_status": sync_status,
        "side_quality_issues": side_quality_issues,
        "rag_gate": {
            "passed": len(ingest_reasons) == 0,
            "reasons": ingest_reasons,
            "note": "CSV 적재·동기화 단계 기준이다. 이 단계에서 문제가 발견되면 세션 전체 지표를 valid/RAG에서 제외한다. 보정·임계값 검증과 지표별 품질 게이트는 analysis.rag_evidence를 따른다.",
        },
    }

    session_stem = []
    for side in ("left", "right"):
        if side in parsed:
            session_stem.append(Path(parsed[side]["qc"]["file_name"]).stem)
    default_out = OUT_ROOT / "__".join(session_stem)
    out_dir = Path(args.out_dir) if args.out_dir else default_out
    out_dir.mkdir(parents=True, exist_ok=True)
    full_path = out_dir / "balance_analysis.json"
    summary_path = out_dir / "balance_summary.json"
    ingest_path = out_dir / "ingest_qc.json"
    npz_path = out_dir / "normalized_input.npz"

    input_meta = {
        "input_type": "left_right_csv" if len(parsed) == 2 else "single_foot_csv",
        "files": {side: {"path": parsed[side]["qc"]["path"], "sha256": parsed[side]["qc"]["sha256"]} for side in parsed},
        "time_sync_status": sync_status,
        "time_sync": sync_qc,
        "ingest_rag_gate": ingest_qc["rag_gate"],
        "gyro_units": {side: parsed[side]["qc"]["gyro_units_input"] for side in parsed},
        "left_present": "left" in parsed,
        "right_present": "right" in parsed,
        "independent_ground_truth": False,
        "pressure_calibration_confirmed": bool(cfg.pressure_calibration_confirmed),
        "pressure_thresholds_validated": bool(cfg.pressure_thresholds_validated),
    }
    limitations = [
        "no_independent_contact_gait_or_balance_labels_in_csv_pipeline",
        "pressure_and_gyro_calibration_validation_flags_default_false",
        "heel_and_ball_two_point_sensors_do_not_observe_whole_plantar_surface",
        "exploratory_contact_events_and_rest_periods_are_not_clinical_or_crisis_evidence",
    ]
    if len(parsed) < 2:
        limitations.insert(0, "only_one_foot_csv_provided_bilateral_metrics_unavailable")
    summary = build_summary(
        analysis,
        generated_from=source_label,
        scope="csv_auto_balance_analysis",
        input_meta=input_meta,
        limitations=limitations,
    )

    analysis_text = json.dumps(analysis, ensure_ascii=False, indent=2) + "\n"
    summary_text = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    ingest_text = json.dumps(ingest_qc, ensure_ascii=False, indent=2) + "\n"
    full_path.write_text(analysis_text, encoding="utf-8")
    summary_path.write_text(summary_text, encoding="utf-8")
    ingest_path.write_text(ingest_text, encoding="utf-8")
    np.savez_compressed(npz_path, **_normalized_npz_payload(t_ms, feet_for_analysis))
    figure_paths = generate_all_figures(t_ms, feet_for_analysis, analysis, out_dir / "figures")
    return {
        "outputs": {
            "analysis": str(full_path), "summary": str(summary_path),
            "ingest_qc": str(ingest_path), "normalized_input": str(npz_path),
            "figures": [str(p) for p in figure_paths],
        },
        "source": source_label,
        "sync_status": sync_status,
        "ingest_rag_gate": ingest_qc["rag_gate"],
        "rag_eligible_metric_groups": analysis["rag_evidence"]["rag_eligible_metric_groups"],
        "rag_excluded_count": len(analysis["rag_evidence"]["excluded"]),
        "sides": {
            side: {
                "available": (analysis["sides"].get(side) or {}).get("available", False),
                "heel_quality": ((analysis["sides"].get(side) or {}).get("heel") or {}).get("quality"),
                "ball_quality": ((analysis["sides"].get(side) or {}).get("ball") or {}).get("quality"),
            }
            for side in ("left", "right")
        },
        "bilateral_available": analysis["bilateral"].get("available"),
        "bilateral_quality": analysis["bilateral"].get("quality"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = run_analysis(args)
    except (ValueError, FileNotFoundError, TypeError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(json.dumps({"status": "ok", **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
