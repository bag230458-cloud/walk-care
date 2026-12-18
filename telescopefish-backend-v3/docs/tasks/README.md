# 작업 문서

> 새 백엔드 작업은 [DB 설계 및 B01~B07 개발 문서](../backend/README.md)를 따른다. 아래 기존 세션 분할은 참고로 보존한다. 새 문서는 최신 프론트 요구사항과 사용자 요청인 RAG를 반영하며 B01에서 DB부터 구현·검증한다.

개발 세션 하나에 작업 문서 하나를 준다. 무엇을 만들지는 `docs/features/`, API와 DB 형식은 `docs/api-db-spec.md`가 기준이다. 작업 문서에는 범위, 순서, 확인 방법만 적는다.

## 순서

같은 줄은 차례대로, 서로 다른 줄은 동시에 진행한다. 동시에 돌리는 세션은 3개까지다.

| 단계 | A. 보행 | B. 공공데이터·AI | C. 케이스 |
| --- | --- | --- | --- |
| 0 | [00 서버 뼈대](00-server-base.md) (병합까지 끝낸 뒤 1단계 시작) · [01 펌웨어](01-firmware.md)는 동시에 시작해도 됨 | | |
| 1 | [02 보행 수신](02-ingest.md) | [05 공공데이터](05-public-data.md) | [08 케이스·안부](08-cases.md) |
| 2 | [03 지표·점수](03-analysis.md) | [06 AI 추천](06-agent.md) | [09 상담·연계](09-consults.md) |
| 3 | [04 재생·히트맵](04-replay.md) | [07 대상자·시연 관리](07-elders-demo.md) | [10 알림](10-notifications.md) |
| 4 | [11 복지사 화면](11-web-worker.md) → [12 어르신·보호자 앱](12-web-apps.md) → [13 통합·배포](13-integration.md) | | |

## 시작 전에 사람이 정할 것

| 항목 | 제안값 | 막히는 작업 |
| --- | --- | --- |
| 돌봄 필요도 계산식 | [03](03-analysis.md)의 안 | 03 |
| DB 위치 | Supabase PostgreSQL 확정. 로컬 검증은 아래 Docker, 앱 스키마는 care_app | B01, B07 |

시연 대상자 기록은 12-18에 정했다. 팀장 실측(`slipper`)과 가상 어르신 B(`virtual`)를 나눈다. 기준은 [`../gait-signals.md`](../gait-signals.md)다.

코드를 만드는 프롬프트는 [`../prompts/README.md`](../prompts/README.md)에 상세하게 쓰고 기록한다. 이 폴더의 문서는 범위를 정하는 요약이다.

## 실행 방법

로컬 DB는 한 번만 띄운다.

```bash
docker run -d --name gait-pg -e POSTGRES_PASSWORD=dev -p 5433:5432 postgres:17
export TEST_DATABASE_URL=postgresql://postgres:dev@localhost:5433/postgres
```

작업마다 폴더와 브랜치를 새로 만든다. 문서와 코드가 `main`에 커밋돼 있어야 새 폴더에도 들어간다.

```bash
git worktree add ../task-08 -b task/08-cases main
cd ../task-08
opencode run -m "openrouter/deepseek/deepseek-v4.1-flash-1214" --title 08-cases \
  "docs/tasks/08-cases.md를 읽고 그대로 구현해. 수정 가능 범위 밖을 고쳐야 하면 멈추고 알려 줘. 끝나면 확인 명령의 결과와 못 한 항목을 알려 줘."
```

- 모델 이름은 OpenRouter를 연결한 뒤 `opencode models`에서 확인하고 그대로 쓴다.
- 중간에 권한을 묻지 않게 하려면 `--auto`를 붙인다. 명령을 확인 없이 실행하므로 작업 폴더 안에서만 쓴다.
- 이어서 시킬 때는 같은 폴더에서 `opencode run -c "..."`를 쓴다.
- 두 번 고쳐도 안 되면 새 세션에서 Sonnet 5.5에 오류와 관련 파일만 준다.

## 병합 전 확인

1. 바뀐 파일이 모두 작업 문서의 '수정 가능' 안에 있다: `git diff --stat main`
2. 확인 명령이 통과한다. 에이전트의 말만 믿지 않고 직접 한 번 돌린다.
3. 인증키, Wi-Fi 비밀번호, 사업계획서 원문이 들어가지 않았다.
4. `main`에 병합한 뒤 전체 테스트를 한 번 돌리고, 진행 중인 다른 작업 폴더에도 `main`을 합친다.

## 서버 공통 약속

서버 작업(02~10)은 모두 이 약속을 따른다. 00에서 만들고, 그 뒤에는 바꾸지 않는다.

- Python, FastAPI, psycopg 3, SQL 파일 마이그레이션. ORM은 쓰지 않는다.
- 모듈은 `server/app/<모듈>/` 폴더 하나다. `router.py`에 경로, `service.py`에 로직을 둔다. `main.py`가 각 폴더의 `router.py`를 자동으로 등록하므로 모듈을 추가할 때 `main.py`를 고치지 않는다.
- 주기 작업은 모듈의 `jobs.py`에 `JOBS = [(초, 함수)]`로 둔다. 이것도 자동으로 등록된다.
- 테이블은 00에서 한 번에 만든다. 컬럼이 더 필요하면 멈추고 알린다.
- 테스트는 실행할 때마다 임시 스키마를 만들어 쓴다. 동시에 돌리는 세션끼리 자료가 섞이지 않는다.
- 새 파이썬 패키지가 필요하면 설치하지 말고 알린다. 예외는 작업 문서에 적힌 패키지뿐이다.

다른 모듈의 기능은 아래 함수로만 부른다. 00에서는 로그만 남기는 빈 함수로 만들고, 담당 작업에서 채운다. 이름과 인자는 바꾸지 않는다.

| 함수 | 하는 일 | 채우는 작업 |
| --- | --- | --- |
| `core.auth.require(*roles)` | 로그인과 역할 확인 (FastAPI 의존성) | 00 |
| `core.access.check_elder(conn, user, elder_id, log=True)` | 연결된 대상자인지 확인, 아니면 403. `log`가 참이면 `access_logs`에 기록 | 00 |
| `core.consent.has_consent(conn, elder_id, scope)` | 현재 동의 상태 | 00 |
| `core.time.now_kst()`, `core.time.iso(dt)` | 한국 시간, 응답 형식 | 00 |
| `ingest.service.process_batch(conn, elder_id, side, batch, source)` | 묶음 하나를 걸음과 분 통계로 바꿈. 슬리퍼와 재생이 같이 씀 | 02 |
| `ingest.service.recent_fsr(elder_id, source, seconds)` | 최근 좌우 압력 값 | 02 |
| `ingest.service.recent_raw(elder_id, source, seconds)` | 최근 좌우 원시 값(가속도, 자이로, 압력, 시각). 빠진 값은 `null` | 02 |
| `analysis.service.check_posture(conn, elder_id, source)` | 자세 이상 규칙. 새로 생겼으면 `{"event_key", "text"}`, 아니면 `None` | 03 |
| `analysis.service.live_deviation(conn, elder_id, source)` | 지금 걸음이 평소와 다른지. `/live`의 `deviation` 형식. 학습 전이면 `None` | 03 |
| `analysis.service.recompute(conn, elder_id, date, source)` | 일별 지표, 기준선, 점수를 다시 계산 | 03 |
| `welfare.service.search_services(conn, region_code=None, target=None, keywords=None, limit=10)` | 복지서비스 목록 (도구 ①) | 05 |
| `welfare.service.get_service(conn, service_id)` | 서비스 상세. 없으면 `None` (도구 ②) | 05 |
| `welfare.service.search_places(conn, lat=None, lng=None, radius_m=1500, types=None)` | 시설·제공기관·급식소 (도구 ③) | 05 |
| `welfare.service.active_alerts(conn, region_code)` | 발효 중인 한파·폭염 특보 | 05 |
| `agent.service.reclassify(conn, case_id, facts, need_type)` | 후보를 규칙으로 다시 나눔. 두 값은 바뀐 뒤의 전체 값이며, 요청에 없는 값은 부르는 쪽이 저장된 값으로 채운다 | 06 |
| `elders.service.collection_status(conn, elder_id)` | 수신 상태 `ok`, `stale`, `virtual`, `none`, `withdrawn` 중 하나 | 07 |
| `cases.service.ensure_case(conn, elder_id, trigger, score_id=None, event_key=None, text=None)` | 열린 케이스가 없으면 만들고, 있으면 이유를 더한 뒤 id를 돌려줌. `posture`, `edge_alert`, `sudden_drop`이면 보호자에게 자동 요청. 같은 `event_key`가 닫힌 케이스를 포함해 이미 있으면 아무것도 하지 않음 | 08 |
| `cases.service.cancel_pending_checkins(conn, elder_id)` | 기다리던 안부 요청 취소 | 08 |
| `notifications.service.notify(conn, user_id, kind, title, body, case_id=None)` | 앱 안 알림 저장과 푸시 전송 | 10 |
