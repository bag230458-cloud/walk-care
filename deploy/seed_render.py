#!/usr/bin/env python3
"""Render 배포용 초기 데이터 준비 (멱등).

- 계정·대상자·보호자·동의·기기: app.seed (DEMO_PASSWORD, DEVICE_KEYS 필요)
- 공공데이터 샘플 + RAG 동기화: welfare.service.load_samples (서비스 데이터가 비어 있을 때)
- 어르신 B 가상 활동·케이스·AI 추천: tools.seed_virtual_demo.seed_demo (아직 없을 때만, 검토 대기 상태)
- REFRESH_PUBLIC_DATA=1 + DATA_GO_KR_KEY가 있으면 실공공데이터 캐시 갱신을 시도(실패해도 서비스는 계속)

실제 사용자 개인정보·실측 위치·로컬 발표 DB는 이전하지 않는다.
DB 주소/접속 예외 원문·traceback·비밀값은 출력하지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "telescopefish-backend-v3" / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from app import seed as seed_module  # noqa: E402
from app.core.db_url import DbUrlError, validate_startup_db_env  # noqa: E402
from app.welfare import service as welfare_service  # noqa: E402
from tools import seed_virtual_demo  # noqa: E402


def main() -> int:
    try:
        database_url, _ = validate_startup_db_env()
    except DbUrlError as exc:
        print(f"[seed] database configuration error: {exc}", file=sys.stderr)
        return 2
    schema = os.environ.get("CARE_APP_SCHEMA", "care_app").strip() or "care_app"
    demo_password = os.environ.get("DEMO_PASSWORD", "")
    device_keys = os.environ.get("DEVICE_KEYS", "")
    if not demo_password:
        print("[seed] DEMO_PASSWORD is required", file=sys.stderr)
        return 2

    try:
        with psycopg.connect(database_url, row_factory=dict_row, options=f"-c search_path={schema}") as conn:
            # 1) 계정·대상자·보호자·동의·기기 (idempotent)
            seed_result = seed_module.seed(conn, demo_password=demo_password, device_keys=device_keys)
            conn.commit()

            # 2) 공공데이터 샘플 + RAG (서비스가 비어 있을 때만)
            service_count = conn.execute("SELECT count(*) AS n FROM welfare_services").fetchone()["n"]
            welfare_loaded = {}
            if service_count == 0:
                welfare_loaded = welfare_service.load_samples(conn)
                conn.commit()

            # 3) 어르신 B 가상 활동·케이스·추천 (아직 없을 때만, 검토 대기 상태)
            daily_count = conn.execute("SELECT count(*) AS n FROM daily_metrics WHERE elder_id = 2").fetchone()["n"]
            case_count = conn.execute("SELECT count(*) AS n FROM cases WHERE elder_id = 2").fetchone()["n"]
            demo_result = None
            demo_skipped = None
            if daily_count == 0 and case_count == 0:
                try:
                    demo_result = seed_virtual_demo.seed_demo(conn)
                    conn.commit()
                except Exception as exc:  # noqa: BLE001 - 배포 로그에 클래스만 남긴다
                    conn.rollback()
                    demo_skipped = f"seed_demo_failed:{type(exc).__name__}"
            else:
                demo_skipped = "existing_demo_data_preserved"

            # 4) 선택: 실공공데이터 캐시 갱신 (키가 있을 때만, 실패해도 계속)
            refresh_results = {}
            if os.environ.get("REFRESH_PUBLIC_DATA") == "1" and os.environ.get("DATA_GO_KR_KEY", "").strip():
                for source in ("central", "local", "facility", "meal", "weather"):
                    try:
                        res = welfare_service.refresh_cache(conn, source)
                        conn.commit()
                        refresh_results[source] = {"count": res.get("count"), "cache": res.get("cache"), "error": res.get("error")}
                    except Exception as exc:  # noqa: BLE001
                        conn.rollback()
                        refresh_results[source] = {"error": type(exc).__name__}

            summary = {
                "seed": seed_result,
                "welfare_loaded": welfare_loaded,
                "welfare_services": conn.execute("SELECT count(*) AS n FROM welfare_services").fetchone()["n"],
                "demo": demo_result if demo_result else {"skipped": demo_skipped},
                "refresh_public_data": refresh_results,
                "cases": conn.execute("SELECT count(*) AS n FROM cases").fetchone()["n"],
                "recommendation_items": conn.execute("SELECT count(*) AS n FROM recommendation_items").fetchone()["n"],
                "pending_recommendations": conn.execute("SELECT count(*) AS n FROM recommendation_items WHERE review_status = 'pending'").fetchone()["n"],
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
    except DbUrlError as exc:
        print(f"[seed] database configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - never print connection exception text or traceback
        print(
            f"[seed] failed: {type(exc).__name__} "
            "(database connection or seed error; check DATABASE_URL and database availability)",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
