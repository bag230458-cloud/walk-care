#!/usr/bin/env python3
"""발표자용 가상 낙상 의심 이벤트 시작 CLI (source=simulated_fall, demo_only=true).

실제 낙상 감지·전화·문자·푸시·119 신고는 실행하지 않는다.
사용:
  .venv/bin/python fall_demo.py --base-url http://127.0.0.1:8000 --participant A
  .venv/bin/python fall_demo.py --reset
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import requests


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="가상 낙상 의심 시연 이벤트를 서버에 시작합니다(내부 데모 계정 전용).")
    parser.add_argument("--base-url", default=os.environ.get("WALKCARE_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--account", default="sw_kim", help="복지사/운영자 데모 계정")
    parser.add_argument("--participant", default="A", help="대상 참여자(기본 A)")
    parser.add_argument("--reset", action="store_true", help="현재 시연을 종료하고 다음 시연을 준비")
    parser.add_argument("--status", action="store_true", help="새로 만들지 않고 현재 이벤트 상태만 조회")
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")
    session = requests.Session()
    resp = session.post(base + "/api/login", json={"account_id": args.account}, timeout=10)
    if resp.status_code != 200:
        print(f"로그인 실패: HTTP {resp.status_code} {resp.text[:200]}", file=sys.stderr)
        return 1
    if args.status:
        resp = session.get(base + "/api/fall-events/current", params={"participant_id": args.participant}, timeout=10)
    elif args.reset:
        resp = session.post(base + "/api/fall-events/reset", json={"participant_id": args.participant}, timeout=10)
    else:
        resp = session.post(base + "/api/fall-events", json={"participant_id": args.participant}, timeout=10)
    if resp.status_code != 200:
        print(f"요청 실패: HTTP {resp.status_code} {resp.text[:300]}", file=sys.stderr)
        return 1
    data = resp.json()
    print(json.dumps({
        "accepted": data.get("accepted"),
        "duplicate": data.get("duplicate"),
        "event_id": data.get("event_id"),
        "participant_id": data.get("participant_id"),
        "source": data.get("source"),
        "demo_only": data.get("demo_only"),
        "status": data.get("status"),
        "status_label": data.get("status_label"),
        "occurred_at": data.get("occurred_at"),
        "elder_deadline_at": data.get("elder_deadline_at"),
        "remaining_response_seconds": data.get("remaining_response_seconds"),
        "handoff_reason": data.get("handoff_reason"),
        "notice": data.get("notice"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
