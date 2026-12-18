"""Seed the separate elder B demo review case on the v3 demo database.

This is explicit example input, not automatic anomaly detection: elder B keeps
her existing virtual history, no data is created for elder 9 (real slipper),
and all review items start pending so the guardian sees nothing before approval.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import timedelta

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from app.agent import service as agent_service  # noqa: E402
from app.core.db_url import DbUrlError, validate_postgres_url  # noqa: E402
from app.core.time import now_kst  # noqa: E402
from app.recommendations import service as recommendation_service  # noqa: E402

ELDER_ID = 2
FACTS = {"ltc_grade": "yes", "lives_alone": "yes", "low_income": "yes"}
NOTE = "평소 4,000걸음·최근 1,900/1,850걸음 수동 예시 입력(자동 탐지 아님)"
REVIEWABLE_IDS = ("WLF00001155", "WLF00006237", "WLF00005567")


def _run_main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    schema = os.environ.get("CARE_APP_SCHEMA", "care_app")
    if not url:
        print("DATABASE_URL is required", file=sys.stderr)
        return 2
    with psycopg.connect(url, row_factory=dict_row, options=f"-c search_path={schema}") as conn:
        elder = conn.execute("SELECT id, alias, is_demo FROM elders WHERE id = %s", (ELDER_ID,)).fetchone()
        if elder is None or not elder["is_demo"]:
            print("elder B demo row not found", file=sys.stderr)
            return 2
        existing_case = conn.execute(
            "SELECT id FROM cases WHERE elder_id = %s AND status <> 'closed' ORDER BY id DESC LIMIT 1",
            (ELDER_ID,),
        ).fetchone()
        if existing_case is not None:
            print(f"elder B already has an open case: {existing_case['id']}", file=sys.stderr)
            return 1
        if conn.execute("SELECT count(*) AS n FROM daily_metrics WHERE elder_id = %s", (ELDER_ID,)).fetchone()["n"]:
            print("elder B already has daily_metrics; refusing to overwrite", file=sys.stderr)
            return 1
        if conn.execute("SELECT count(*) AS n FROM rag_chunks").fetchone()["n"] == 0:
            print("RAG cache is empty; run welfare samples/refresh first", file=sys.stderr)
            return 1
        worker = conn.execute(
            "SELECT id, role, username, display_name FROM users WHERE username = 'worker1'"
        ).fetchone()
        if worker is None or worker["role"] != "worker":
            print("worker1 account not found", file=sys.stderr)
            return 1

        today = now_kst().date()
        start = today - timedelta(days=28)
        for offset in range(26):
            conn.execute(
                "INSERT INTO daily_metrics(elder_id, date, source, valid, steps, gait_changed, still_max_min, "
                "stance_diff_pct, stride_cv_pct, heel_to_ball_ms) VALUES (%s, %s, 'virtual', true, 4000, false, 95, 3.2, 3.1, 118)",
                (ELDER_ID, start + timedelta(days=offset)),
            )
        for offset, steps in ((26, 1900), (27, 1850)):
            conn.execute(
                "INSERT INTO daily_metrics(elder_id, date, source, valid, steps, gait_changed, still_max_min, "
                "stance_diff_pct, stride_cv_pct, heel_to_ball_ms) VALUES (%s, %s, 'virtual', true, %s, false, 95, 3.2, 3.1, 118)",
                (ELDER_ID, start + timedelta(days=offset), steps),
            )
        conn.execute(
            "INSERT INTO care_scores(elder_id, source, computed_at, score, level, trend, change_date, weights_version, evidence) "
            "VALUES (%s, 'virtual', %s, 76, 'watch', 'sudden_drop', %s, 'example-input-demo', %s)",
            (ELDER_ID, now_kst(), start + timedelta(days=26), Jsonb([{"kind": "example_input", "note": NOTE}])),
        )
        conn.execute(
            "INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status) "
            "VALUES (%s, 'virtual', 'steps', %s, 4000, 300, 26, 'ready')",
            (ELDER_ID, today),
        )
        case_id = conn.execute(
            "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, facts, reasons) "
            "VALUES (%s, 'sudden_drop', 'escalated', %s, %s, %s, %s) RETURNING id",
            (ELDER_ID, worker["id"], now_kst(), Jsonb(FACTS), Jsonb([{"kind": "example_input", "note": NOTE}])),
        ).fetchone()["id"]
        previous_key = os.environ.get("OPENROUTER_API_KEY")
        os.environ["OPENROUTER_API_KEY"] = ""
        try:
            run = agent_service.agent_ask(conn, worker, case_id)
        finally:
            if previous_key is None:
                os.environ.pop("OPENROUTER_API_KEY", None)
            else:
                os.environ["OPENROUTER_API_KEY"] = previous_key
        run_id = run["run_id"]
        items = conn.execute(
            "SELECT id, kind, service_id, place_id, name, group_name, review_status, data_confidence, evidence "
            "FROM recommendation_items WHERE agent_run_id = %s ORDER BY kind, id",
            (run_id,),
        ).fetchall()
        services = [row for row in items if row["kind"] == "service"]
        by_id = {row["service_id"]: row for row in services}
        for service_id in REVIEWABLE_IDS:
            row = by_id.get(service_id)
            if row is None or row["group_name"] == "excluded" or row["data_confidence"].get("level") != "high":
                conn.rollback()
                print(f"demo seed condition failed for {service_id}", file=sys.stderr)
                return 1
        if not (by_id[REVIEWABLE_IDS[0]]["evidence"] or []):
            conn.rollback()
            print("approved demo candidate has no RAG evidence", file=sys.stderr)
            return 1
        guardian_view = recommendation_service.list_me_recommendations(
            conn, conn.execute("SELECT id, role, username, display_name FROM users WHERE username = 'guardian1'").fetchone()
        )
        if guardian_view["items"]:
            conn.rollback()
            print("guardian can see recommendations before approval", file=sys.stderr)
            return 1
        conn.commit()
        print(json.dumps({
            "case_id": case_id,
            "run_id": run_id,
            "elder_id": ELDER_ID,
            "reviewable_service_ids": list(REVIEWABLE_IDS),
            "items": [
                {
                    "id": row["id"], "kind": row["kind"], "service_id": row["service_id"],
                    "name": row["name"], "group": row["group_name"], "review_status": row["review_status"],
                    "confidence": row["data_confidence"].get("level"),
                    "evidence_count": len(row["evidence"] or []),
                }
                for row in items
            ],
            "guardian_visible_before_approval": 0,
            "llm": run["llm"],
        }, ensure_ascii=False, indent=2))
        return 0


def main() -> int:
    try:
        validate_postgres_url(os.environ.get("DATABASE_URL", ""), "DATABASE_URL")
    except DbUrlError as exc:
        print(f"seed configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        return _run_main()
    except DbUrlError as exc:
        print(f"seed configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - never print connection exception text or traceback
        print(
            f"seed failed: {type(exc).__name__} "
            "(database connection or seed error; check DATABASE_URL and database availability)",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
