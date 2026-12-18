# B01. DB·서버 기반·인증

상태: 문서 준비, 구현 전. 이 문서와 짝 프롬프트는 DeepSeek 개발 세션 한 개의 범위다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 목표와 선행 조건

프론트 문서가 요구하는 DB·서버 기반·인증를 실제 PostgreSQL 기반으로 구현한다.

선행 조건: 없음. 이 모듈 안에서 DB 검증을 가장 먼저 끝낸다.

공통 계약: [백엔드 안내](../README.md), [DB 설계](../database-design.md). API의 세부 JSON은 `docs/api-db-spec.md`를 읽고 그대로 쓴다. 현재 시험용 web 구현에 맞춰 최신 문서를 되돌리지 않는다.

## 먼저 읽을 것

- `docs/backend/database-design.md 전체`
- `docs/api-db-spec.md 전체, 특히 DB 스키마`
- `docs/prompts/P14-web-base.md의 API 층·계정`
- `docs/web-mock-data.md 2~3장`
- `docs/features/01-common.md A1~A2`

## 파일 소유권

수정 가능: server/migrations/**, server/app/core/**, server/app/main.py, server/app/auth/**, server/app/seed.py, server/app/*/service.py(공통 인터페이스 자리만), server/tests/conftest.py, server/tests/test_database.py, server/tests/test_auth.py, server/requirements.txt, server/.env.example, server/README.md, 루트 .gitignore, docs/api-db-spec.md(DB 절과 DB 변경 기록만)

범위 밖의 파일이나 API 변경이 필요하면 임의로 변경하지 않고 원인과 필요한 변경을 보고한다. 다른 세션의 변경은 되돌리지 않는다. 전체 공통 파일은 B01만 소유하고 다른 모듈은 자기 경로에 router.py/jobs.py를 추가한다.

## API 책임

모든 경로 앞에 `/api/v1`이 붙는다. 아래의 경로와 역할·필드는 명세를 따른다.

- `GET /health`
- `POST /auth/login`
- `GET /me`

## 구현 순서

1. 1단계 DB 계약: 이미 동기화된 docs/api-db-spec.md DB 절과 database-design.md v3의 32개 업무 테이블·컬럼·키·FK·updated_at을 대조한다. 불일치는 구현 전에 보고하고 기존 API JSON·경로는 변경하지 않는다.
2. 2단계 DB 구현: 001_init.sql(기존 25개+ingest_receipts), 002_workflow.sql(업무 3개), 003_rag.sql(RAG 3개), schema_migrations와 checksum 검증을 만든다. 적용 중 advisory lock, 각 버전은 트랜잭션으로 실행한다. 이미 적용한 SQL은 수정하지 않는다.
3. 3단계 DB 인수: 실제 PostgreSQL의 독립 테스트 스키마에서 빈 DB 생성·재실행·실패 롤백·FK·부분 UNIQUE·동시 INSERT를 검증한다. 이 검증 전에는 API 구현으로 넘어가지 않는다.
4. 4단계 서버: FastAPI /api/v1, psycopg 연결·트랜잭션, KST 변환, 통일 오류, 400 VALIDATION 변환, 모듈 router.py와 jobs.py 자동 등록, health를 만든다. 프로세스 하나에서 실행한다.
5. 5단계 인증: 해시 비밀번호와 서명·만료 검증 토큰(7일), require(*roles), check_elder(conn,user,elder_id,log=True), has_consent(conn,elder_id,scope), now_kst()/iso()를 구현한다. DB URL·비밀번호·토큰 비밀키를 코드에 넣지 않는다.
6. 6단계 시드: 프론트 문서의 7계정과 9대상자·보호자 연결·동의를 반복 실행해도 중복 없이 넣는다. 시연자의 실제 걸음과 프로필은 지어내지 않는다. 분석 점수·케이스·RAG 색인은 담당 모듈이 만든다.
7. 다른 모듈의 공통 함수 이름과 인자는 기존 docs/tasks/README.md를 유지한다. 미구현 함수는 명시적 NotImplementedError를 내고, 가짜 성공을 반환하지 않는다. 테스트에서 대체한 의존성은 보고한다.
8. web/dist가 있으면 정적 화면과 SPA 경로를 제공한다. /api의 없는 경로를 index.html로 바꾸지 않는다. 저장소 루트와 docs·data·.env는 정적 제공하지 않는다.

### v3 추가 구현·검증

- Supabase 전용 care_app 스키마를 사용한다. 테스트 스키마는 분리하고 auth/storage 관리 객체를 수정하지 않는다. 브라우저용 역할의 직접 접근을 차단한다.
- DATABASE_URL과 선택적 MIGRATION_DATABASE_URL을 설정 예시에 이름만 둔다. 실제 연결 값은 출력하지 않는다. Supabase가 없어도 로컬 PostgreSQL에서 DB 검증을 먼저 실행한다.
- updated_at 공통 트리거·변경/no-op UPDATE·권한 경계를 DB 테스트에 포함한다. 컬럼을 명시한 업무 테이블에만 적용한다.
- 001 기반 테이블→002 업무 복구→003 RAG를 파일별로 생성·검증한다. 32개를 한 번에 구현한 뒤 처음 테스트하는 방식으로 진행하지 않는다.

## 인수 기준

- [ ] 32개 업무 테이블+schema_migrations만 생성되고 두 번째 마이그레이션은 무변경이다.
- [ ] 10초/30초 gait_profiles 공존, source별 baseline 공존, 잘못된 FK·상태·빈 상담 거부를 DB에서 확인한다.
- [ ] 열린 케이스·대기 checkin·동일 event_key·동일 receipt·중복 연계·중복 active 문서가 실제 UNIQUE 제약으로 막힌다.
- [ ] 틀린 비밀번호·없는 계정은 같은 문구 401, 다른 역할은 403, 위조·만료 토큰은 401이다.
- [ ] 테스트마다 별도 스키마를 사용하고 일반 DATABASE_URL에는 테스트 정리 작업을 실행하지 않는다.

## 확인 명령

작업 디렉터리는 server/다. 실제 PostgreSQL TEST_DATABASE_URL을 사용하고 테스트 스키마를 분리한다.

```bash
python -m pytest tests/test_database.py tests/test_auth.py -q
python -m compileall -q app
```

테스트가 실패하면 구현을 수정한다. DB나 선행 모듈이 없으면 통과라고 쓰지 않는다. 실제 출력·실행하지 못한 검증을 보고한다. DB/환경이 없을 때는 준비 가능한 테스트와 구현을 남기되 통합 완료는 주장하지 않는다.

## 제외 범위

분석·추천·케이스 실제 로직, 프론트 수정, 외부 배포와 DB 프로비저닝.

## 전달할 프롬프트

[DeepSeek용 B01](../../prompts/backend/B01-database-foundation.md). 파일 전체를 별도 세션에 전달한다. 보낸 뒤에는 원문을 수정하지 않고 수정 프롬프트를 새 파일로 기록한다.
