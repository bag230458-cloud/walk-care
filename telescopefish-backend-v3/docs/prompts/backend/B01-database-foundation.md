# B01. DB·서버 기반·인증 — DeepSeek 구현 프롬프트

너는 이 저장소의 Python/FastAPI/PostgreSQL 백엔드 개발자다. 이번 세션은 B01 하나만 구현한다. 먼저 `CLAUDE.md`를 끝까지 읽고, `docs/backend/README.md`, `docs/backend/database-design.md`, `docs/backend/modules/01-database-foundation.md`를 읽는다. 저장소 루트 PDF/HWP와 비공개 계획서는 열거나 외부로 보내지 않는다.

사용자 결정: 현재 시험용 프론트 코드보다 **docs의 최신 프론트 요구사항**을 기준으로 백엔드를 만든다. AI 추천은 공공 원문 검색 기반 RAG다. 기존 API 경로·필드를 임의로 바꾸지 않는다. RAG는 BM25 검색 청크를 실제 LLM 입력에 넣는 것이 필수이며 이 단계에 벡터 DB나 임베딩 API를 추가하지 않는다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 선행 조건

없음. 이 모듈 안에서 DB 검증을 가장 먼저 끝낸다.

선행 테스트와 현재 파일을 먼저 확인한다. 이미 구현된 부분을 덮어쓰지 말고 필요한 차이만 구현한다. 06:00 이후 신규 기능 금지 등 프로젝트 실행 일정에 해당하면 명시적으로 보고하고 구현을 강행하지 않는다. 이 파일은 구현을 실행하라는 요청을 받은 세션에만 전달한다.

## 필수 참고 자료

- `docs/backend/database-design.md 전체`
- `docs/api-db-spec.md 전체, 특히 DB 스키마`
- `docs/prompts/P14-web-base.md의 API 층·계정`
- `docs/web-mock-data.md 2~3장`
- `docs/features/01-common.md A1~A2`

작업서의 모든 인수 기준까지 읽는다. 문서가 길다는 이유로 mock 데이터를 복사하거나 테스트 없이 끝내지 않는다.

## 수정 가능 범위

server/migrations/**, server/app/core/**, server/app/main.py, server/app/auth/**, server/app/seed.py, server/app/*/service.py(공통 인터페이스 자리만), server/tests/conftest.py, server/tests/test_database.py, server/tests/test_auth.py, server/requirements.txt, server/.env.example, server/README.md, 루트 .gitignore, docs/api-db-spec.md(DB 절과 DB 변경 기록만)

다른 세션도 작업할 수 있으므로 남의 변경을 되돌리지 않는다. 범위 밖의 소스·API 수정이 필요하면 필요한 파일·이유·영향을 보고한다. 프론트 파일은 수정하지 않는다.

## 이번에 만들 것

1. 1단계 DB 계약: 이미 동기화된 docs/api-db-spec.md DB 절과 database-design.md v3의 32개 업무 테이블·컬럼·키·FK·updated_at을 대조한다. 불일치는 구현 전에 보고하고 기존 API JSON·경로는 변경하지 않는다.
2. 2단계 DB 구현: 001_init.sql(기존 25개+ingest_receipts), 002_workflow.sql(업무 3개), 003_rag.sql(RAG 3개), schema_migrations와 checksum 검증을 만든다. 적용 중 advisory lock, 각 버전은 트랜잭션으로 실행한다. 이미 적용한 SQL은 수정하지 않는다.
3. 3단계 DB 인수: 실제 PostgreSQL의 독립 테스트 스키마에서 빈 DB 생성·재실행·실패 롤백·FK·부분 UNIQUE·동시 INSERT를 검증한다. 이 검증 전에는 API 구현으로 넘어가지 않는다.
4. 4단계 서버: FastAPI /api/v1, psycopg 연결·트랜잭션, KST 변환, 통일 오류, 400 VALIDATION 변환, 모듈 router.py와 jobs.py 자동 등록, health를 만든다. 프로세스 하나에서 실행한다.
5. 5단계 인증: 해시 비밀번호와 서명·만료 검증 토큰(7일), require(*roles), check_elder(conn,user,elder_id,log=True), has_consent(conn,elder_id,scope), now_kst()/iso()를 구현한다. DB URL·비밀번호·토큰 비밀키를 코드에 넣지 않는다.
6. 6단계 시드: 프론트 문서의 7계정과 9대상자·보호자 연결·동의를 반복 실행해도 중복 없이 넣는다. 시연자의 실제 걸음과 프로필은 지어내지 않는다. 분석 점수·케이스·RAG 색인은 담당 모듈이 만든다.
7. 다른 모듈의 공통 함수 이름과 인자는 기존 docs/tasks/README.md를 유지한다. 미구현 함수는 명시적 NotImplementedError를 내고, 가짜 성공을 반환하지 않는다. 테스트에서 대체한 의존성은 보고한다.
8. web/dist가 있으면 정적 화면과 SPA 경로를 제공한다. /api의 없는 경로를 index.html로 바꾸지 않는다. 저장소 루트와 docs·data·.env는 정적 제공하지 않는다.

## API

- `GET /health`
- `POST /auth/login`
- `GET /me`

요청과 응답 JSON, null 허용, 역할, 에러, 상태전이는 API 명세에서 직접 확인한다. 목록 기본50개, 공통 error 포맷, KST ISO8601, source 분리, 동의/대상자 접근 확인을 적용한다. 보호자에게 걸음·점수·상담·정확한 위치를 주지 않는다.

### v3 추가 구현·검증

- Supabase 전용 care_app 스키마를 사용한다. 테스트 스키마는 분리하고 auth/storage 관리 객체를 수정하지 않는다. 브라우저용 역할의 직접 접근을 차단한다.
- DATABASE_URL과 선택적 MIGRATION_DATABASE_URL을 설정 예시에 이름만 둔다. 실제 연결 값은 출력하지 않는다. Supabase가 없어도 로컬 PostgreSQL에서 DB 검증을 먼저 실행한다.
- updated_at 공통 트리거·변경/no-op UPDATE·권한 경계를 DB 테스트에 포함한다. 컬럼을 명시한 업무 테이블에만 적용한다.
- 001 기반 테이블→002 업무 복구→003 RAG를 파일별로 생성·검증한다. 32개를 한 번에 구현한 뒤 처음 테스트하는 방식으로 진행하지 않는다.

## 꼭 입증할 결과

- [ ] 32개 업무 테이블+schema_migrations만 생성되고 두 번째 마이그레이션은 무변경이다.
- [ ] 10초/30초 gait_profiles 공존, source별 baseline 공존, 잘못된 FK·상태·빈 상담 거부를 DB에서 확인한다.
- [ ] 열린 케이스·대기 checkin·동일 event_key·동일 receipt·중복 연계·중복 active 문서가 실제 UNIQUE 제약으로 막힌다.
- [ ] 틀린 비밀번호·없는 계정은 같은 문구 401, 다른 역할은 403, 위조·만료 토큰은 401이다.
- [ ] 테스트마다 별도 스키마를 사용하고 일반 DATABASE_URL에는 테스트 정리 작업을 실행하지 않는다.

## 개발 규칙

- Python, FastAPI, psycopg3, SQL 마이그레이션을 사용한다. ORM과 새 패키지는 임의로 추가하지 않는다. B01은 기존 서버 작업서에서 허용한 FastAPI·uvicorn·psycopg·numpy·httpx·pywebpush 및 테스트 도구만 버전을 고정한다.
- 테스트는 실제 PostgreSQL의 독립 스키마를 사용한다. 외부 API·LLM·Push는 fake로 대체하고 실제 호출 성공이라고 보고하지 않는다.
- 관련 동작을 검증하는 테스트를 만들고 최소 구현→검증 순서로 진행한다. 테스트 기대값을 바꿔 실패를 숨기지 않는다.
- secrets·로그인 비밀번호·원문 사업계획서·실제 대상자 개인정보를 코드나 출력에 넣지 않는다.
- 서브에이전트를 띄우지 않는다. 커밋·푸시하지 않는다. 같은 오류를 두 번 고쳐도 해결하지 못하면 그 오류와 재현 방법을 보고한다.
- 이번 제외 범위: 분석·추천·케이스 실제 로직, 프론트 수정, 외부 배포와 DB 프로비저닝.

## 검증과 보고

server/에서 다음을 실행한다.

```bash
python -m pytest tests/test_database.py tests/test_auth.py -q
python -m compileall -q app
```

종료 보고는 한국어로 작성한다: (1) 변경 파일과 기능 (2) DB/API 계약 변경 여부 (3) 실제 검증 출력 (4) fake로 대체한 의존성 (5) 실행하지 못한 검증과 이유 (6) 다음 모듈 연결 지점. 구현하지 않은 경로·실제 장비 검증을 완료했다고 쓰지 않는다.
