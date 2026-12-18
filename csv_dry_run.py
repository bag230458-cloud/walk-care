#!/usr/bin/env python3
"""팀원 CSV(IMU/FSR 분리) → 기존 v1 형식 변환 오프라인 dry-run.

- 서버/API/DB/모델/네트워크를 호출하지 않는다.
- 공통 절대 시작 시각(t0_ms)을 임의로 만들지 않는다.
- 입력 예시 파일은 실측 데이터가 아니므로 발표 DB·학습·기준선에 사용하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.sensor_csv import analyze_record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IMU/FSR CSV 형식 차이를 검증하는 오프라인 dry-run")
    parser.add_argument("--imu", required=True, help="IMU CSV 경로(*_imu.csv)")
    parser.add_argument("--fsr", required=True, help="FSR CSV 경로(*_fsr.csv)")
    parser.add_argument("--side", choices=("left", "right"), default="left")
    parser.add_argument("--right-imu", default=None, help="오른발 IMU CSV(있을 때만 양발 2초/12채널 구조 확인)")
    parser.add_argument("--right-fsr", default=None, help="오른발 FSR CSV")
    parser.add_argument("--include-rows", action="store_true", help="변환된 v1 rows까지 출력")
    args = parser.parse_args(argv)
    result = analyze_record(
        args.imu,
        args.fsr,
        side=args.side,
        right_imu_path=args.right_imu,
        right_fsr_path=args.right_fsr,
        include_rows=args.include_rows,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
