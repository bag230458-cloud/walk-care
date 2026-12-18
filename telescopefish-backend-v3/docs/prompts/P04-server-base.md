# P04. 서버 1단계: 뼈대, DB, 로그인

## 1. 너의 역할과 이번 작업

너는 FastAPI와 PostgreSQL에 익숙한 백엔드 개발자다. 스마트 슬리퍼로 잰 걸음과 복지 공공데이터를 다루는 서버의 **뼈대**를 만든다. 이번에 만든 구조 위에서 다른 개발 세션 여러 개가 동시에 모듈을 채운다. 그래서 기능을 많이 넣는 것보다 **약속한 함수 이름, 테이블, 오류 형식이 정확한 것**이 중요하다.

끝났을 때 되어야 하는 것: 빈 DB에 연결하면 테이블 24개가 생기고, 네 역할이 로그인하고, 새 모듈 폴더를 추가하면 경로가 저절로 등록된다.

## 2. 먼저 읽을 파일

1. `docs/tasks/README.md`의 "서버 공통 약속": 함수 이름과 인자. **이 표가 이번 작업의 계약이다**
2. `docs/api-db-spec.md`의 "개요와 공통 규칙", "경로 목록"의 `/auth/login`·`/me`, "DB 스키마" 전체
3. `docs/tasks/00-server-base.md`
4. `docs/gait-signals.md` 4장: 케이스와 안부 요청 컬럼이 왜 필요한지

저장소 루트의 PDF와 HWP 파일은 열지 않는다. `docs/debate/`, `docs/prompts/`도 읽지 않는다.

## 3. 수정할 수 있는 파일

`server/**`와 저장소 루트의 `.gitignore`뿐이다. `docs/`, `web/`, `ml/`, `data/`는 고치지 않는다. 명세가 틀렸다고 생각되면 고치지 말고 멈춘 뒤 알린다.

## 4. 환경

- Python 3.14, PostgreSQL 17. 로컬 DB는 다음으로 띄운다.
  `docker run -d --name gait-pg -e POSTGRES_PASSWORD=dev -p 5433:5432 postgres:17`
- 쓸 수 있는 패키지: `fastapi`, `uvicorn[standard]`, `psycopg[binary]`, `psycopg_pool`, `python-dotenv`, `numpy`, `httpx`, `pywebpush`, `pytest`. 이 밖의 패키지는 넣지 않는다. 설치한 뒤 실제 버전을 `requirements.txt`에 `==`로 적는다.
- ORM을 쓰지 않는다. SQL은 항상 `%s` 자리표시자로 값을 넘긴다. 문자열을 이어 붙여 SQL을 만들지 않는다.
- 서버 프로세스는 1개다. 실시간 값과 재생 상태를 메모리에 두기 때문이다.

## 5. 폴더

```
server/
  app/
    main.py
    core/        config.py  db.py  errors.py  auth.py  access.py  consent.py  time.py  jobs.py
    auth/        router.py  service.py
    ingest/ analysis/ replay/ welfare/ agent/ elders/ cases/ consults/ notifications/ demo/
                 각각 __init__.py와 service.py (router.py는 만들지 않는다)
    seed.py
  migrations/001_init.sql
  tests/         conftest.py  test_base.py
  requirements.txt   .env.example
```

## 6. 구현 조건

### 6-1. 설정 (`core/config.py`)

환경변수로만 읽는다. `server/.env`가 있으면 불러온다. 필수 값이 없으면 어떤 이름이 없는지 알리고 시작을 멈춘다. 값은 출력하지 않는다.

| 이름 | 필수 | 뜻 |
| --- | --- | --- |
| `DATABASE_URL` | 예 | DB 주소 |
| `SECRET_KEY` | 예 | 토큰 서명 |
| `DEMO_PASSWORD` | 예 | 시연 계정 비밀번호 |
| `DEVICE_KEYS` | 아니요 | `SL01-L:키,SL01-R:키`. 없으면 슬리퍼를 등록하지 않는다 |
| `CHECKIN_DEADLINE_S` | 아니요 | 안부 마감 초. 기본 30 |
| `OPENROUTER_API_KEY`, `AGENT_MODEL`, `DATA_GO_KR_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | 아니요 | 다른 작업에서 쓴다. 이름만 둔다 |

`.env.example`에는 이름과 설명만 적는다.

### 6-2. DB (`core/db.py`)

- `psycopg_pool.ConnectionPool`, `row_factory=dict_row`, 최대 10개.
- `get_conn()`: FastAPI 의존성. 요청 하나가 트랜잭션 하나다. 정상이면 커밋, 예외면 롤백.
- `tx()`: 주기 작업용 컨텍스트 매니저. 규칙은 같다.
- 경로 함수는 `async def`가 아니라 `def`로 쓴다. psycopg 동기 연결이 이벤트 루프를 막지 않게 하기 위해서다.
- 마이그레이션: `schema_migrations(name, applied_at)`을 두고 `migrations/*.sql`을 이름순으로, 적용하지 않은 것만, 파일마다 트랜잭션 하나로 적용한다. 두 서버가 동시에 켜져도 겹치지 않게 advisory lock을 쓴다.

### 6-3. 테이블 (`001_init.sql`)

`docs/api-db-spec.md`의 테이블 24개를 컬럼 이름 그대로 만든다. `∈`로 적힌 값 목록은 모두 `CHECK` 제약으로, FK와 UNIQUE, INDEX도 명세대로 만든다. 명세 표에 더할 것은 다음뿐이다.

| 테이블 | 더할 것 | 이유 |
| --- | --- | --- |
| `cases` | `facts jsonb`, `need_type text null` | 명세 본문에 있음 |
| `cases` | `reasons jsonb not null default '[]'` | 이유 누적 |
| `cases` | `CREATE UNIQUE INDEX one_open_case ON cases(elder_id) WHERE status <> 'closed'` | 열린 케이스는 한 사람에 하나 |
| `checkins` | `CREATE UNIQUE INDEX one_pending_checkin ON checkins(case_id) WHERE result IS NULL` | 기다리는 요청은 케이스에 하나 |

- 대상자에 딸린 테이블의 FK는 `ON DELETE CASCADE`로 하지 않는다. 지우는 순서는 시연 초기화 작업에서 정한다.
- 시각은 모두 `timestamptz`다.

### 6-4. 시간 (`core/time.py`)

- `now_kst()`: `Asia/Seoul` 시간대가 붙은 현재 시각
- `iso(dt)`: `2026-12-19T03:12:00+09:00` 형식. 초까지만. `None`이면 `None`. DB에서 UTC로 나온 값도 KST로 바꾼다
- `kst_date(dt)`: 한국 시간 기준 날짜. 하루 경계는 0시

### 6-5. 오류 (`core/errors.py`)

모든 오류는 `{"error": {"code", "message", "detail"}}` 하나의 모양이다. `message`는 화면에 그대로 보여 줄 한국어 문장이다.

| 코드 | HTTP |
| --- | --- |
| `VALIDATION` | 400. FastAPI의 기본 422도 400으로 바꾼다. `detail`에 필드 이름을 넣는다 |
| `UNAUTHORIZED` | 401 |
| `FORBIDDEN` | 403 |
| `NOT_FOUND` | 404. 없는 경로도 같은 모양 |
| `CONFLICT` | 409 |
| `UPSTREAM` | 503 |

예상하지 못한 예외는 500이며 같은 모양으로 답하고, 내용은 서버 로그에만 남긴다. 다른 모듈은 `raise ApiError("CONFLICT", "이미 답한 요청입니다")`처럼 쓴다.

### 6-6. 로그인 (`core/auth.py`, `auth/`)

- 비밀번호는 `hashlib.scrypt`와 사용자별 소금으로 저장하고 `hmac.compare_digest`로 비교한다.
- 토큰은 표준 라이브러리로 만든다. `base64url(json{uid, role, exp}) + "." + base64url(HMAC-SHA256)`. 유효기간은 7일이다. 서명을 먼저 확인한 뒤에 내용을 읽는다.
- `require(*roles)`: `Authorization: Bearer`를 확인하고 사용자 dict(`id`, `role`, `username`, `display_name`)를 돌려주는 의존성을 만든다. 토큰이 없거나 틀리거나 지났으면 401, 역할이 다르면 403. 인자가 없으면 로그인만 확인한다.
- `POST /auth/login` `{username, password}` → `{token, role, user_id, elder_id}`. 어르신은 자기 대상자, 보호자는 연결된 대상자 중 id가 가장 작은 것, 나머지는 `null`.
- 아이디가 없을 때와 비밀번호가 틀렸을 때의 응답이 완전히 같아야 한다. 아이디가 없어도 해시 계산을 한 번 해서 걸리는 시간도 비슷하게 한다. 문구는 "아이디나 비밀번호가 맞지 않습니다".
- `GET /me` → `{user_id, role, display_name, elders: [{id, alias}]}`.

### 6-7. 접근과 동의

- `check_elder(conn, user, elder_id, log=True)`: 없는 대상자는 404. 복지사는 `elders.worker_id`가 자기일 때, 보호자는 `guardians`에 있을 때, 어르신은 `elders.user_id`가 자기일 때, `admin`은 모두 허용. 아니면 403. 허용하면 `log`가 참일 때 `access_logs`에 남기고, 대상자 행을 돌려준다.
- `has_consent(conn, elder_id, scope)`: `consents`에서 그 범위의 가장 최근 행. 행이 없으면 `False`.

### 6-8. 모듈 자동 등록과 주기 작업

- `main.py`는 `app/` 아래 폴더를 훑어 `router.py`가 있으면 그 `router`를 `/api/v1` 아래에 등록한다. 모듈을 추가할 때 `main.py`를 고치지 않는다. 불러오다 실패하면 조용히 넘기지 말고 서버 시작을 멈춘다.
- 모듈의 `jobs.py`에 `JOBS = [(초, 함수)]`가 있으면 등록한다. 함수는 인자가 없다. 서버가 켜진 직후 한 번 돌리고, 그 뒤 그 간격으로 돌린다. 스레드에서 실행해 요청을 막지 않는다. 같은 작업이 겹쳐 돌지 않게 하고, 예외가 나도 기록만 하고 다음 차례에 다시 돈다.
- `GET /api/v1/health` → `{"ok": true, "db": true}`. 로그인 없이 부를 수 있다. DB가 안 되면 503.
- `web/dist`가 있으면 같은 주소로 화면을 준다. `/worker/elders`처럼 파일이 아닌 주소는 `index.html`을 준다. 단 `/api/`로 시작하는 없는 주소는 JSON 404다.

### 6-9. 빈 함수

`docs/tasks/README.md`의 표에서 이번에 채우지 않는 함수를 각 모듈 `service.py`에 **이름과 인자를 그대로** 두고, 로그 한 줄만 남기게 한다. 돌려주는 값은 다음과 같다.

`process_batch` → `None`, `recent_fsr` → `{"L": None, "R": None}`, `recent_raw` → `{"L": [], "R": []}`, `check_posture` → `None`, `live_deviation` → `None`, `recompute` → `None`, `ensure_case` → `None`, `cancel_pending_checkins` → `0`, `notify` → `None`, `search_services`·`search_places`·`active_alerts` → `[]`, `get_service` → `None`, `reclassify` → `None`, `collection_status` → `"none"`.

### 6-10. 기본 자료 (`seed.py`)

`python -m app.seed`로 실행한다. 몇 번을 실행해도 결과가 같다(`ON CONFLICT`). 이미 있는 동의 이력은 건드리지 않는다.

| id | 가명 | 출생 연도 | 동 | 보호자 (관계, 계정) | 가상 이력 | `is_demo` |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 어르신 A | 1948 | 신당동 | 자녀, `guardian2` | 노인맞춤돌봄서비스 `using` | 참 |
| 2 | 어르신 B | 1945 | 황학동 | 자녀, `guardian1` | 급식·돌봄 지원 이용 여부 `unknown` | 참 |
| 3 | 어르신 C | 1942 | 약수동 | 배우자, `guardian3` | 없음 | 참 |
| 4 | 어르신 D | 1951 | 다산동 | 없음 | 노인맞춤돌봄서비스 `using` | 참 |
| 5 | 어르신 E | 1947 | 중림동 | 자녀, `guardian3` | 없음 | 참 |
| 6 | 어르신 F | 1954 | 필동 | 형제, `guardian3` | 없음 | 참 |
| 7 | 어르신 G | 1949 | 청구동 | 자녀, `guardian3` | 없음 | 참 |
| 8 | 어르신 H | 1943 | 회현동 | 없음 | 없음 | 참 |
| 9 | 시연자 | 값 없음 | 신당동 | 자녀, `guardian1` | 없음 | 거짓 |

- 9번은 슬리퍼를 실제로 신는 팀원이다. 실명을 쓰지 않는다. `birth_year`는 `null`을 허용한다.
- `guardian1`이 2번과 9번 모두의 보호자다. 발표에서 보호자 휴대폰 한 대로 두 흐름을 보여 주기 위해서다.
- 계정: `worker1`(1~9 담당), `guardian1~3`, `elder1`(9번), `elder2`(2번), `admin1`. 비밀번호는 모두 `DEMO_PASSWORD`다.
- 동의: `gait`는 모두 참. `guardian_alert`는 보호자가 있는 대상자만 참.
- `region_code`는 `11140`. 동 중심 좌표는 확실히 아는 값이 없으므로 `null`로 두고, 지어내지 않는다.
- 슬리퍼: `DEVICE_KEYS`에 있는 기기를 9번에 연결한다. 이름 끝의 `-L`, `-R`로 발을 정한다. 키는 SHA-256 해시만 저장한다.

### 6-11. 시험 도구 (`tests/conftest.py`)

- `TEST_DATABASE_URL`로 연결한다. 시험을 실행할 때마다 이름이 겹치지 않는 스키마를 만들어 마이그레이션과 기본 자료를 넣고, 끝나면 지운다. `search_path`로 나눈다.
- 시험 하나가 끝나면 그 시험이 넣은 자료가 다음 시험에 남지 않게 한다.
- `client`, `conn`, `login("worker1")`(헤더 dict를 돌려줌)을 fixture로 준다. 시험 중에는 주기 작업을 자동으로 돌리지 않는다.

## 7. 시험

`tests/test_base.py`에 최소 다음을 넣는다.

1. 빈 스키마에 마이그레이션을 두 번 적용해도 오류가 없고 테이블이 24개(+`schema_migrations`)다.
2. 네 역할의 로그인이 되고, 틀린 비밀번호와 없는 아이디의 응답 본문이 같다.
3. 토큰의 한 글자를 바꾸거나 기한이 지나면 401이다.
4. 보호자가 `worker` 전용 경로를 부르면 403이다(시험용 경로를 시험 안에서 만든다).
5. `guardian1`은 2번과 9번만 통과하고 1번은 403, 없는 대상자는 404다. 통과하면 `access_logs`가 한 줄 는다.
6. 필드가 빠진 요청은 400 `VALIDATION`이고, 없는 `/api/v1/` 경로는 JSON 404다.
7. 같은 사람의 열린 케이스를 두 개 넣으면 DB가 거절한다.
8. `iso()`가 UTC 값을 KST로 바꾼다. UTC 15:00이 다음 날 0시로 넘어가는 경우를 넣는다.
9. 주기 작업 하나가 예외를 내도 다른 작업은 계속 돈다.

실행: `cd server && python -m pytest -q`

시험이 실패하면 기대값을 바꾸지 말고 구현을 고친다.

## 8. 하지 말 것

- 다른 모듈의 실제 기능, 화면, 배포 설정을 만들지 않는다.
- 커밋하지 않는다. 하위 에이전트를 띄우지 않는다.
- 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.

## 9. 끝나면 보고할 것

- 시험의 실제 출력과 설치한 패키지 버전
- 만든 파일 목록, 명세에서 애매해서 직접 정한 것과 이유, 확인하지 못한 것
