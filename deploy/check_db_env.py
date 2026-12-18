#!/usr/bin/env python3
"""Validate runtime and migration PostgreSQL URLs before Render startup.

Prints only variable names and safe guidance; never prints URL values,
passwords, query strings, exception text, or tracebacks.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "telescopefish-backend-v3" / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app.core.db_url import DbUrlError, validate_startup_db_env  # noqa: E402


def main() -> int:
    try:
        validate_startup_db_env()
    except DbUrlError as exc:
        print(f"[render] database configuration error: {exc}", file=sys.stderr)
        return 2
    print("[render] database environment OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
