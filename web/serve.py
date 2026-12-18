#!/usr/bin/env python3
"""새 웹 프론트엔드(web/)를 기존 백엔드 API/모델/DB와 함께 서빙하는 로컬 실행 래퍼.

기존 app/, static/, 모델, DB는 수정하지 않는다. app.server.STATIC_DIR만 web/으로
지정해 `/`와 `/static/*` 요청이 새 웹 자산을 가리키도록 한다. API 라우트·세션·권한은
기존 서버를 그대로 사용한다.

참고: 여러 역할이 동시에 1초 폴링하고 낙상 이벤트를 트리거하면 기존 SQLite 연결이
동시에 열고 닫히며 WAL 전환 락에서 대기하는 현상이 로컬 시연 중 관찰되었다(기존
app/ 코드는 그대로 둔다). 이 래퍼에서는 API 라우트 처리에 프로세스 내 RLock을 걸어
SQLite 연결 수명주기를 직렬화한다. 정적 파일은 락 없이 서빙된다.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent
ROOT_DIR = WEB_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import server as walkcare_server  # noqa: E402

walkcare_server.STATIC_DIR = WEB_DIR
_API_LOCK = threading.RLock()
_original_route_api = walkcare_server.WalkCareHandler._route_api


def _locked_route_api(self, method: str, path: str, query):  # type: ignore[no-untyped-def]
    with _API_LOCK:
        return _original_route_api(self, method, path, query)


walkcare_server.WalkCareHandler._route_api = _locked_route_api


def main() -> int:
    return walkcare_server.main()


if __name__ == "__main__":
    raise SystemExit(main())
