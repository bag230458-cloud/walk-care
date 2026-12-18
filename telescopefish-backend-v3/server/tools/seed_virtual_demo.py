#!/usr/bin/env python3
"""Prepare virtual elder B (elder_id=2) 30-day activity demo and run real analysis + RAG.

- Only touches elder_id=2 (is_demo=true). Never creates or changes data for real slipper elder 9.
- 28 baseline days (weekly pattern 3400..4600, median 4000, MAD 400) + 2 drop days 1900/1850.
- Runs app.analysis.service.recompute (MAD/CUSUM trend, baseline, care_scores → ensure_case)
  and app.agent.service.agent_ask (real RAG retrieval + rule matching, LLM skipped if unset).
- Leaves review_status pending for presentation first screen (no prior approval).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app.agent import service as agent_service  # noqa: E402
from app.core.db_url import DbUrlError, validate_postgres_url  # noqa: E402
from app.analysis import service as analysis_service  # noqa: E402
from app.core.time import iso, now_kst  # noqa: E402

ELDER_ID = 2
ELDER_ALIAS = "어르신 B"
WEEKLY_PATTERN = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
DROP_DAYS = [1900, 1850]
BASELINE_DAYS = 28


def demo_days(today):
    start = today - timedelta(days=BASELINE_DAYS + len(DROP_DAYS) - 1)
    steps: list[int] = []
    for i in range(BASELINE_DAYS):
        steps.append(WEEKLY_PATTERN[i % len(WEEKLY_PATTERN)])
    steps.extend(DROP_DAYS)
    return [(start + timedelta(days=i), value) for i, value in enumerate(steps)]


def clear_virtual_demo(conn) -> None:
    reviews = conn.execute(
        "SELECT count(*) AS n FROM recommendation_review_events WHERE recommendation_item_id IN "
        "(SELECT id FROM recommendation_items WHERE elder_id = %s)",
        (ELDER_ID,),
    ).fetchone()["n"]
    requests = conn.execute(
        "SELECT count(*) AS n FROM guardian_service_requests WHERE elder_id = %s", (ELDER_ID,)
    ).fetchone()["n"]
    if reviews or requests:
        raise RuntimeError("elder 2 already has review/request history; restore the pending backup instead of deleting history")
    conn.execute(
        "DELETE FROM rag_retrievals WHERE agent_run_id IN "
        "(SELECT ar.id FROM agent_runs ar JOIN cases c ON c.id = ar.case_id WHERE c.elder_id = %s)",
        (ELDER_ID,),
    )
    conn.execute("DELETE FROM recommendation_items WHERE elder_id = %s", (ELDER_ID,))
    conn.execute(
        "DELETE FROM agent_runs WHERE case_id IN (SELECT id FROM cases WHERE elder_id = %s)",
        (ELDER_ID,),
    )
    conn.execute("DELETE FROM case_events WHERE elder_id = %s", (ELDER_ID,))
    conn.execute(
        "DELETE FROM checkins WHERE case_id IN (SELECT id FROM cases WHERE elder_id = %s)",
        (ELDER_ID,),
    )
    # Keep the existing open case id when re-running, but clear stale manual reasons.
    conn.execute(
        "UPDATE cases SET reasons = '[]'::jsonb, facts = %s WHERE elder_id = %s AND status <> 'closed'",
        (Jsonb({"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}), ELDER_ID),
    )
    conn.execute("DELETE FROM care_scores WHERE elder_id = %s", (ELDER_ID,))
    conn.execute("DELETE FROM baselines WHERE elder_id = %s", (ELDER_ID,))
    conn.execute("DELETE FROM daily_metrics WHERE elder_id = %s", (ELDER_ID,))
    conn.execute("DELETE FROM elder_reports WHERE elder_id = %s", (ELDER_ID,))


def seed_demo(conn) -> dict:
    elder = conn.execute(
        "SELECT id, alias, is_demo, worker_id, region_code FROM elders WHERE id = %s FOR UPDATE",
        (ELDER_ID,),
    ).fetchone()
    if elder is None or elder["alias"] != ELDER_ALIAS or not elder["is_demo"]:
        raise RuntimeError("elder 2 (어르신 B, is_demo=true) not found; refusing to seed")
    worker = conn.execute(
        "SELECT id, role, username, display_name FROM users WHERE role = 'worker' AND id = %s",
        (elder["worker_id"],),
    ).fetchone()
    if worker is None:
        raise RuntimeError("assigned worker for elder 2 not found")

    clear_virtual_demo(conn)
    today = now_kst().date()
    days = demo_days(today)
    for day, steps in days:
        conn.execute(
            """
            INSERT INTO daily_metrics(
                elder_id, date, source, valid, steps, active_min, still_max_min, night_still_min,
                stance_diff_pct, stride_diff_pct, stride_cv_pct, heel_to_ball_ms,
                load_ratio_lr, gait_changed, gait_out, gait_valid, wear_min, missing_reason
            ) VALUES (%s, %s, 'virtual', true, %s, 45, 60, 420, 5.0, 2.0, 4.0, 150,
                      NULL, false, NULL, NULL, NULL, NULL)
            """,
            (ELDER_ID, day, steps),
        )

    last_day = days[-1][0]
    analysis_service.recompute(conn, ELDER_ID, last_day, "virtual")
    case = conn.execute(
        "SELECT id, trigger, status FROM cases WHERE elder_id = %s ORDER BY opened_at DESC, id DESC LIMIT 1",
        (ELDER_ID,),
    ).fetchone()
    if case is None:
        raise RuntimeError("analysis recompute did not create a case")
    conn.execute(
        "UPDATE cases SET facts = %s WHERE id = %s",
        (Jsonb({"ltc_grade": "yes", "lives_alone": "yes", "low_income": "yes"}), int(case["id"])),
    )
    run = agent_service.agent_ask(conn, dict(worker), int(case["id"]), None)

    score = conn.execute(
        "SELECT score, level, trend, change_date, computed_at, evidence, missing FROM care_scores "
        "WHERE elder_id = %s AND source = 'virtual' ORDER BY computed_at DESC, id DESC LIMIT 1",
        (ELDER_ID,),
    ).fetchone()
    baseline = conn.execute(
        "SELECT median, mad, n_valid_days, status, cusum, as_of FROM baselines "
        "WHERE elder_id = %s AND source = 'virtual' AND metric = 'steps' ORDER BY as_of DESC LIMIT 1",
        (ELDER_ID,),
    ).fetchone()
    items = conn.execute(
        """
        SELECT ri.id, ri.kind, ri.source, ri.service_id, ri.place_id, ri.name, ri.group_name,
               ri.review_status, ri.data_confidence->>'level' AS confidence,
               jsonb_array_length(ri.evidence) AS evidence_count, ri.reason
        FROM recommendation_items ri
        WHERE ri.agent_run_id = %s AND ri.recommendation_revision = 1
        ORDER BY ri.id
        """,
        (run["run_id"],),
    ).fetchall()
    return {
        "elder_id": ELDER_ID,
        "alias": elder["alias"],
        "source": "virtual",
        "days": len(days),
        "baseline_days": BASELINE_DAYS,
        "last_day": last_day.isoformat(),
        "recent_steps": DROP_DAYS,
        "score": {
            "score": score["score"] if score else None,
            "level": score["level"] if score else None,
            "trend": score["trend"] if score else None,
            "change_date": score["change_date"].isoformat() if score and score["change_date"] else None,
        },
        "score_range": {
            "min": sum(int(c.get("min_points", 0)) for c in (score["evidence"] or [])) if score else None,
            "max": sum(int(c.get("max_points", 0)) for c in (score["evidence"] or [])) if score else None,
        },
        "classification": run.get("classification"),
        "quotes_count": sum(len(r.get("quotes") or []) for r in (run.get("recommendations") or [])),
        "baseline": {
            "median": float(baseline["median"]) if baseline and baseline["median"] is not None else None,
            "mad": float(baseline["mad"]) if baseline and baseline["mad"] is not None else None,
            "n_valid_days": baseline["n_valid_days"] if baseline else None,
            "status": baseline["status"] if baseline else None,
            "cusum": float(baseline["cusum"]) if baseline and baseline["cusum"] is not None else None,
        },
        "case": {"id": int(case["id"]), "trigger": case["trigger"], "status": case["status"]},
        "agent_run": {
            "run_id": run["run_id"],
            "llm": run["llm"],
            "note": run.get("note"),
            "type": (run.get("classification") or {}).get("type"),
            "label": (run.get("classification") or {}).get("label"),
            "tool_calls": run.get("tool_calls"),
        },
        "recommendations": [
            {
                "id": row["id"],
                "kind": row["kind"],
                "source": row["source"],
                "service_id": row["service_id"],
                "place_id": row["place_id"],
                "name": row["name"],
                "group": row["group_name"],
                "review_status": row["review_status"],
                "confidence": row["confidence"],
                "evidence_count": row["evidence_count"],
            }
            for row in items
        ],
        "recommendation_count": len(items),
        "pending_count": sum(1 for row in items if row["review_status"] == "pending"),
    }


def _run_main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", default=os.environ.get("CARE_APP_SCHEMA", "care_app"))
    args = parser.parse_args()
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        print("DATABASE_URL is required", file=sys.stderr)
        return 2
    with psycopg.connect(database_url, row_factory=dict_row, options=f"-c search_path={args.schema}") as conn:
        result = seed_demo(conn)
        conn.commit()
    print(json.dumps(result, ensure_ascii=False, indent=2))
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
