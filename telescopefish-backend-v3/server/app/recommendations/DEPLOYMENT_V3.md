# v3 비공개 배포(Render/Supabase) 준비 체크리스트

> 값은 문서·Git에 쓰지 않는다. 실제 실행은 로컬 `v3_runtime/env.sh`처럼 비공개 환경변수로만 주입한다.

## 1. 구성요소와 현재 구동 방식

- **백엔드**: `telescopefish-backend-v3/server`의 FastAPI. `python -m uvicorn app.main:app --host 127.0.0.1 --port 8101` (Render Web Service에서는 `0.0.0.0`과 `$PORT`).
  - 라우터 자동 발견(`app/*/router.py`), 1초 브리지 job(`app/ingest/jobs.py`), 마이그레이션 CLI(`python -m app.core.migrate --schema care_app`), 시드 CLI(`python -m app.seed`).
- **웹**: `web_v3/` 정적 파일. 로컬은 `v3_web_server.py`가 8100에서 정적 파일 + `/api/*` → `http://127.0.0.1:8101` 리버스 프록시.
  - Render에서는 Static Site(`web_v3`) + Web Service(백엔드) 조합 또는 웹 프록시 서버를 별도 Web Service로 두고 같은 출처 `/api/*`를 백엔드 URL로 프록시. Same-origin이 아니면 CORS/HTTPS 쿠키 정책을 별도 확인.
- **DB**: 로컬 PostgreSQL 17(`55440`) / 비공개 배포는 Supabase Postgres. 스키마는 `care_app`, `schema_migrations` 테이블로 버전·체크섬 관리.
- 기존 발표용 8000, 리허설 8020, GPS 시험 8014는 v3 배포 대상과 분리한다.

## 2. 필수 설정 이름 (값은 비공개)

### 백엔드
- 필수: `DATABASE_URL`, `SECRET_KEY`, `DEMO_PASSWORD`
- 권장/선택: `MIGRATION_DATABASE_URL`(마이그레이션 전용), `CARE_APP_SCHEMA=care_app`, `DEVICE_KEYS`(슬리퍼 2대 키, 쉼표 구분 `SL01-L:<key>,SL01-R:<key>`), `CHECKIN_DEADLINE_S=30`, `LOCATION_TTL_S=1800`, `LOCATION_MAX_ACCURACY_M=200`
- 기능 선택: `DATA_GO_KR_KEY`(공공데이터 refresh), `OPENROUTER_API_KEY`·`AGENT_MODEL`(LLM 설명; 없으면 규칙 후보+fallback), `VAPID_*`(푸시)
- 로컬 전용: `GPS_BRIDGE_DB`(8014 SQLite 경로, 운영/Supabase에는 설정하지 않음)
- 금지: 로컬 `v3_runtime/env.sh`·`server/.env`·`.env`·키 파일을 서버 이미지/저장소에 포함하지 않는다.

### 웹
- `V3_WEB_HOST`, `V3_WEB_PORT`, `V3_BACKEND_URL`, `apiBase`
- 시연 통합 로그인: 로컬은 `LOCAL_UNIFIED_LOGIN=1`(localhost Host에서만 `admin`/`admin` 허용), 공개 배포는 `UNIFIED_DEMO_LOGIN=1` + 강한 `UNIFIED_DEMO_PASSWORD`(미설정 시 `DEMO_PASSWORD`). `UNIFIED_DEMO_LOGIN=0` 또는 미설정이면 공개 통합 로그인이 비활성화된다.
- **주의**: `web_v3/js/config.js`에는 비밀번호가 없으며 계정 목록만 있다. 공개 배포에서도 `admin`/`admin`은 거부되고, 시연 통합 로그인은 환경변수로 설정한 강한 공통 비밀번호를 입력한 참여자만 사용할 수 있다.

## 3. DB 연결·권한

- Supabase는 전용 애플리케이션 DB role/세션 풀러 connection string 사용. `DATABASE_URL`은 백엔드용, `MIGRATION_DATABASE_URL`은 DDL 권한 있는 마이그레이션용으로 분리한다.
- 마이그레이션 러너는 `care_app`만 생성/변경하고 advisory lock으로 동시 실행을 직렬화하며 `PUBLIC`, Supabase `anon`/`authenticated`의 schema/table/sequence/function 권한을 회수한다. `public`, `auth`, `storage`는 건드리지 않는다.
- 실제 Supabase role ACL과 connection pooler 동작은 로컬 시험만으로 보장되지 않으므로 배포 후 별도 확인 필요.
- DB 백업(`*.dump`)과 운영 로그는 배포 산출물·공개 저장소에 포함하지 않는다.

## 4. 마이그레이션·시드 순서

1. 새 배포 전 DB 백업(`pg_dump --format=custom`), 복원 테스트(`pg_restore --list` 또는 temp DB 복원).
2. `cd telescopefish-backend-v3/server && python -m app.core.migrate --schema care_app`
   - 순서: `001_init` → `002_workflow` → `003_rag` → `004_recommendation_workflow` → `005_recommendation_guards`. **005는 재작성하지 않는다.**
3. `python -m app.seed` (`DEMO_PASSWORD`, `DEVICE_KEYS` 필요) — 계정 7개, 대상자 9명, 보호자 연결, 동의 18건, 기기 2대.
4. 공공데이터 캐시:
   - `python -m app.welfare...` 대신 운영에서는 admin `POST /api/v1/admin/cache/refresh` 또는 샘플 적재 후 RAG `sync_all`. `DATA_GO_KR_KEY`가 없으면 `no_key`로 기존 캐시 보존.
   - 현재 로컬 캐시: welfare 134, places 52, rag_chunks 255.
5. 선택: `python tools/seed_demo_elder_b.py` — 어르신 B 예시 케이스(사례 6)와 승인 전 pending 추천 11개 생성. 발표용 로컬에만 사용.
6. 검증: `pytest -q`(실제 테스트 DB) + `python -m compileall -q app`, `/api/v1/health`.
7. **발표 첫 화면**은 `care_app`의 사례 6 pending 상태. 승인/신청 검증 결과는 별도 dump(`v3_demo_verified_state_*.dump`)로 분리한다.

## 5. 기존 버전 복귀 절차

1. 공유 서버가 있으면 트래픽을 먼저 차단하고 소유 세션과 재기동 시점을 합의한다. (다른 세션 서버를 임의 종료하지 않는다.)
2. 이전 릴리스 코드/이미지로 되돌린다. 005 이후 코드는 `agent_runs.recommendation_current_revision`을 쓰므로, 005 이전 코드로 되돌리면 같은 005 DB에서 구버전 동작이 제대로 갱신하지 않는다.
3. 따라서 005 이전으로 완전 복귀하려면 **005 적용 전 백업**(`v3_demo_before_005_*.dump`)을 별도 DB로 복원해 `DATABASE_URL`을 전환하거나 기존 DB를 백업으로 복구한다. 004/005는 additive 마이그레이션이지만 코드-스키마 짝을 맞춰야 한다.
4. 이전 웹 정적 파일도 함께 되돌리고 `/api/v1/health`, 로그인, `/elders`, `/cases/6/recommendations`(또는 해당 환경 케이스), `/me/recommendations`, `/ingest/batch`/`/live`를 확인한다.
5. 복원 후 `schema_migrations` 버전/체크섬과 재기동한 서버 포트를 기록한다.

## 6. 배포·공개 저장소에서 제외할 항목

`v3_runtime/**`(env.sh, pgdata, 로그, pid, backups), `키*.txt`, 실제 `.env*`, `server/.venv/`, `telescopefish-backend-v3/gps/var/**`(SQLite 위치·배치, server.log, server.pid), 원본 센서·GPS 원문 데이터, `AI_RECORDS/**`, `.playwright-mcp/`, `.omo/`, `backup/`, `.git`/임시 dump/스크린샷 검증 산출물, 실제 시연 비밀번호·인증키.
- `8014`는 인증 없는 위치 API가 있으므로 인터넷 공개·터널 금지. 사설 LAN 시험용으로만 둔다.
- 시연용 로그인 기본값·예시 모드·모의 기능은 비공개 시연 접근 통제 뒤에만 두고 외부에 공개하지 않는다.
