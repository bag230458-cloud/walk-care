#!/usr/bin/env python3
"""오프라인 실측 평가 CLI.

예:
  .venv/bin/python ml/experiments/right_foot/field_eval/evaluate_field.py \
    --sensor-csv /path/final_eval.csv \
    --records ml/experiments/right_foot/field_eval/field_validation_final_evaluation_34col.csv \
    --observations ml/experiments/right_foot/field_eval/observation_labels_template.csv \
    --out-dir ml/experiments/right_foot/field_eval/results/my_final_eval

관찰 라벨 파일이 없거나 확정 라벨이 없으면 정확도·F1 등은 null로 남고
데이터 품질·예측 확률·모델 불일치까지만 출력한다(종료 코드 0).
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

FIELD_EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = FIELD_EVAL_DIR.parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.experiments.right_foot.field_eval.errors import FieldValidationError  # noqa: E402
from ml.experiments.right_foot.field_eval.pipeline import run_field_evaluation  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="오른발 실측 CSV 오프라인 평가 (모델 재학습·임계값 변경·축 회전 없음)")
    p.add_argument("--sensor-csv", required=True, help="새 원시 센서 CSV (t_ms, ax..gz, fsr_heel, fsr_ball)")
    p.add_argument("--records", required=True, help="34열 실측 기록표 CSV (한 파일에 record_type 하나)")
    p.add_argument("--observations", default=None, help="별도 관찰 라벨 CSV (없으면 정답 없이 품질·확률만 출력)")
    p.add_argument("--out-dir", required=True, help="결과 저장 디렉터리")
    p.add_argument("--calibration-records", default=None, help="(선택) 보정용 34열 기록표. 최종 평가와 분리 확인용")
    p.add_argument("--calibration-sensor-csv", default=None, help="(선택) 보정용 원시 센서 CSV. --calibration-records와 함께 전달")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        summary = run_field_evaluation(
            sensor_csv=args.sensor_csv,
            records_csv=args.records,
            out_dir=args.out_dir,
            observations_csv=args.observations,
            calibration_records_csv=args.calibration_records,
            calibration_sensor_csv=args.calibration_sensor_csv,
        )
    except FieldValidationError as exc:
        print(f"ERROR [{exc.code}] {exc.message}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - 예상 밖 오류는 스택과 함께 비정상 종료
        traceback.print_exc()
        print(f"ERROR unexpected: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "status": summary["status"],
        "execution_mode": summary["execution_mode"],
        "models_executed": summary.get("models_executed"),
        "record_type": summary["record"]["record_type"],
        "record_id": summary["record"]["record_id"],
        "independent_ground_truth_available": summary["independent_ground_truth_available"],
        "candidate_windows": summary.get("window_counts", {}).get("candidate_windows"),
        "input_valid_windows": summary.get("window_counts", {}).get("input_valid_windows"),
        "input_invalid_windows": summary.get("window_counts", {}).get("input_invalid_windows"),
        "out_dir": str(Path(args.out_dir)),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
