#!/usr/bin/env python3
"""Seed the verified virtual activity history for demo elder B (source='virtual' only).

Synthetic/demo data only. Does not create slipper measurements or mix with source='slipper'.
Daily values are inserted explicitly (not claimed as automatic step detection), then B05
recompute() derives baselines, trend, and demo-1 care score.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.analysis import service  # noqa: E402
from app.core import db  # noqa: E402

BASELINE_WEEK = [3400, 3600, 3800, 4000, 4200, 4400, 4600]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--elder", type=int, default=2)
    parser.add_argument("--start", default="2026-11-20")
    parser.add_argument("--drop", nargs="*", type=int, default=[1900, 1850])
    parser.add_argument("--apply", action="store_true", help="DB에 저장하고 recompute 실행")
    args = parser.parse_args()

    start = date.fromisoformat(args.start)
    rows: list[dict] = []
    for i, steps in enumerate(BASELINE_WEEK * 4):
        rows.append({
            "date": start + timedelta(days=i), "steps": steps, "valid": True,
            "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118,
            "missing_reason": {"stride_length": "unverified", "source_note": "virtual_demo_fixture"},
        })
    for i, steps in enumerate(args.drop):
        rows.append({
            "date": start + timedelta(days=28 + i), "steps": steps, "valid": True,
            "stance_diff_pct": 4.8, "stride_cv_pct": 3.9, "heel_to_ball_ms": 130,
            "missing_reason": {"stride_length": "unverified", "source_note": "virtual_demo_fixture"},
        })
    if not args.apply:
        print(json.dumps({"mode": "dry_run", "rows": [{"date": d.isoformat(), "steps": s} for d, s in ((r["date"], r["steps"]) for r in rows)], "note": "가상 일별 기록 예시이며 자동 걸음 탐지 결과가 아니다."}, ensure_ascii=False, indent=2))
        return 0
    with db.tx() as conn:
        for row in rows:
            conn.execute(
                """
                INSERT INTO daily_metrics(
                    elder_id, date, source, valid, steps, stance_diff_pct, stride_cv_pct,
                    heel_to_ball_ms, missing_reason
                ) VALUES (%s, %s, 'virtual', %s, %s, %s, %s, %s, %s)
                ON CONFLICT (elder_id, date, source) DO UPDATE SET
                    valid=EXCLUDED.valid, steps=EXCLUDED.steps, stance_diff_pct=EXCLUDED.stance_diff_pct,
                    stride_cv_pct=EXCLUDED.stride_cv_pct, heel_to_ball_ms=EXCLUDED.heel_to_ball_ms,
                    missing_reason=EXCLUDED.missing_reason
                """,
                (
                    args.elder, row["date"], row["valid"], row["steps"], row["stance_diff_pct"],
                    row["stride_cv_pct"], row["heel_to_ball_ms"], Jsonb(row["missing_reason"]),
                ),
            )
        for index in range(len(rows)):
            service.recompute(conn, args.elder, rows[index]["date"], "virtual")
    print(json.dumps({"mode": "applied", "elder": args.elder, "days": len(rows), "source": "virtual"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
