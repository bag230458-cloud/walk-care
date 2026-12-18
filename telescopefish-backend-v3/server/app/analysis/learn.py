"""Train and optionally save a 10s/30s personal gait profile from stored step_cycles."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from app.analysis import service
from app.core import db


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="저장된 step_cycles로 개인 보행 프로필을 학습한다.")
    parser.add_argument("--elder", type=int, required=True)
    parser.add_argument("--source", choices=("slipper", "replay"), default="slipper")
    parser.add_argument("--window-s", type=int, choices=(10, 30), default=10)
    parser.add_argument("--version", required=True)
    parser.add_argument("--start", default=None, help="ISO 시각(선택)")
    parser.add_argument("--end", default=None, help="ISO 시각(선택)")
    parser.add_argument("--save", action="store_true", help="gait_profiles에 저장(동일 버전은 409)")
    args = parser.parse_args(argv)

    def _parse(value: str | None) -> datetime | None:
        if not value:
            return None
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    start = _parse(args.start)
    end = _parse(args.end)
    with db.tx() as conn:
        profile = service.train_profile(
            conn, args.elder, source=args.source, window_s=args.window_s,
            version=args.version, start=start, end=end,
        )
        if args.save:
            profile = service.save_profile(conn, {"role": "admin", "id": 0}, args.elder, profile)
    print(json.dumps(profile, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
