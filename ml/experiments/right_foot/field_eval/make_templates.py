#!/usr/bin/env python3
"""34열 기록표 2종과 별도 관찰 라벨 양식을 다시 생성한다."""
from __future__ import annotations

import sys
from pathlib import Path

FIELD_EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = FIELD_EVAL_DIR.parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.experiments.right_foot.field_eval.records import (  # noqa: E402
    RECORD_TYPE_CALIBRATION, RECORD_TYPE_FINAL, write_observation_template, write_records_template,
)

if __name__ == "__main__":
    write_records_template(FIELD_EVAL_DIR / "field_validation_final_evaluation_34col.csv", RECORD_TYPE_FINAL)
    write_records_template(FIELD_EVAL_DIR / "field_validation_calibration_34col.csv", RECORD_TYPE_CALIBRATION)
    write_observation_template(FIELD_EVAL_DIR / "observation_labels_template.csv")
    print("templates regenerated")
