#!/usr/bin/env python3
"""기존 공개 검증·실측 예측 CSV 재집계 정정표 생성 (모델 실행 없음)."""
from __future__ import annotations

import sys
from pathlib import Path

FIELD_EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = FIELD_EVAL_DIR.parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.experiments.right_foot.field_eval.public_validation import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
