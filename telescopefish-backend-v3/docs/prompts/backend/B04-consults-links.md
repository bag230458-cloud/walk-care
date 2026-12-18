# B04. 상담·서비스 연계·보호자 신청 요청 — DeepSeek 구현 프롬프트

너는 이 저장소의 Python/FastAPI/PostgreSQL 백엔드 개발자다. 이번 세션은 B04 하나만 구현한다. 먼저 `CLAUDE.md`를 끝까지 읽고, `docs/backend/README.md`, `docs/backend/database-design.md`, `docs/backend/modules/04-consults-links.md`를 읽는다. 저장소 루트 PDF/HWP와 비공개 계획서는 열거나 외부로 보내지 않는다.

사용자 결정: 현재 시험용 프론트 코드보다 **docs의 최신 프론트 요구사항**을 기준으로 백엔드를 만든다. AI 추천은 공공 원문 검색 기반 RAG다. 기존 API 경로·필드를 임의로 바꾸지 않는다. RAG는 BM25 검색 청크를 실제 LLM 입력에 넣는 것이 필수이며 이 단계에 벡터 DB나 임베딩 API를 추가하지 않는다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 선행 조건

B01, B03, B06. B06이 없으면 공공 캐시 fixture로 단위 검증만 가능하며 통합 완료로 보고하지 않는다.

선행 테스트와 현재 파일을 먼저 확인한다. 이미 구현된 부분을 덮어쓰지 말고 필요한 차이만 구현한다. 06:00 이후 신규 기능 금지 등 프로젝트 실행 일정에 해당하면 명시적으로 보고하고 구현을 강행하지 않는다. 이 파일은 구현을 실행하라는 요청을 받은 세션에만 전달한다.

## 필수 참고 자료

- `docs/prompts/P15-web-cases.md의 상담·종결`
- `docs/prompts/P21-web-plan-data.md의 신청 요청`
- `docs/prompts/P22-web-plan-family.md의 제안받은 지원`
- `docs/prompts/P24-web-plan-cases.md의 연계 진행`
- `docs/features/06-worker-consult.md`
- `docs/api-db-spec.md의 상담·service-links·me/services`

작업서의 모든 인수 기준까지 읽는다. 문서가 길다는 이유로 mock 데이터를 복사하거나 테스트 없이 끝내지 않는다.

## 수정 가능 범위

server/app/consults/**, server/app/cases/router.py(종결 위임 연결만), server/app/cases/service.py(종결 위임·조회 집계 연결만), server/tests/test_consults.py, server/tests/test_service_requests.py

다른 세션도 작업할 수 있으므로 남의 변경을 되돌리지 않는다. 범위 밖의 소스·API 수정이 필요하면 필요한 파일·이유·영향을 보고한다. 프론트 파일은 수정하지 않는다.

## 이번에 만들 것

1. 상담과 선택한 서비스·시설 연계를 한 트랜잭션으로 저장한다. source+service_id 또는 place_id를 실제 캐시와 대조하고 meal도 허용한다. summary는 필수, link인데 선택 항목이 없으면 400, 과거 next_date는 400이다.
2. 케이스 안의 같은 서비스/시설은 기존 service_link를 사용한다. 상담 이력은 각각 보존하고 기존 연계의 진행 상태·requested_at을 초기화하지 않는다.
3. F3 전환 proposed→applied/rejected, applied→linked/rejected, linked→applied, rejected→proposed만 허용한다. 종결한 케이스의 변경은 409다.
4. false_alarm/no_need는 closed와 outcome:null, link/monitor는 consulting이다. 명시 종결은 consulting에서만 받고 outcome은 linked/stable/declined 중 하나다. 대기 요청을 cancelled로 닫고 cases의 공통 상태 함수를 사용한다.
5. GET /cases의 next_action/next_date는 최신 상담 기준, 상세는 상담 오래된 순·service_links와 requested_at을 준다. 담당자 밖의 기록을 노출하지 않는다.
6. 보호자에게는 연결되고 guardian_alert가 동의된 대상자의 제안 지원만 준다. 대상자별 가장 최근 케이스(opened_at,id 기준)의 제안은 종결돼도 보인다. 상담 원문을 주지 않는다.
7. 신청 요청은 proposed이면서 requested_at이 null인 행만 조건부 UPDATE한다. 두 번 누르거나 동시 요청이면 하나만 성공하고 나머지는 409다. 실제 기관 신청이나 상태 applied 전환은 하지 않는다.
8. 서비스 설명과 링크는 공공 캐시에서 읽고 시설에 없으면 null이다. requested_at은 복지사가 진행 상태를 바꿔도 유지한다.

## API

- `GET /cases/{id}/consults`
- `POST /cases/{id}/consults`
- `PATCH /service-links/{id}`
- `PATCH /cases/{id} {status:"closed",outcome}`
- `GET /me/services`
- `POST /me/services/{link_id}/request`

요청과 응답 JSON, null 허용, 역할, 에러, 상태전이는 API 명세에서 직접 확인한다. 목록 기본50개, 공통 error 포맷, KST ISO8601, source 분리, 동의/대상자 접근 확인을 적용한다. 보호자에게 걸음·점수·상담·정확한 위치를 주지 않는다.

### v3 추가 구현·검증

- 서비스 신청은 기존 service_links.requested_at에 기록한다. service_requests·문자열 이름 기반 중복 원장을 추가하지 않는다.
- 연계 상태 변경과 신청 요청 뒤 updated_at이 변하고, no-op 재저장이 수정시각을 바꾸지 않는지 확인한다. 의미상 중복 신청은 기존처럼409다.

## 꼭 입증할 결과

- [ ] 상담 도중 연계 삽입이 실패하면 상담과 상태 변경까지 모두 롤백된다.
- [ ] 일반 서비스와 meal 저장·중복 연계·진행 상태 유지·금지 전환을 검증한다.
- [ ] 상담→보호자 조회→신청 요청→복지사 requested_at 확인 흐름이 DB에 남는다.
- [ ] 다른 보호자 접근은 403, 이중 신청은 409, 종결 뒤 이력은 읽을 수 있다.

## 개발 규칙

- Python, FastAPI, psycopg3, SQL 마이그레이션을 사용한다. ORM과 새 패키지는 임의로 추가하지 않는다. B01은 기존 서버 작업서에서 허용한 FastAPI·uvicorn·psycopg·numpy·httpx·pywebpush 및 테스트 도구만 버전을 고정한다.
- 테스트는 실제 PostgreSQL의 독립 스키마를 사용한다. 외부 API·LLM·Push는 fake로 대체하고 실제 호출 성공이라고 보고하지 않는다.
- 관련 동작을 검증하는 테스트를 만들고 최소 구현→검증 순서로 진행한다. 테스트 기대값을 바꿔 실패를 숨기지 않는다.
- secrets·로그인 비밀번호·원문 사업계획서·실제 대상자 개인정보를 코드나 출력에 넣지 않는다.
- 서브에이전트를 띄우지 않는다. 커밋·푸시하지 않는다. 같은 오류를 두 번 고쳐도 해결하지 못하면 그 오류와 재현 방법을 보고한다.
- 이번 제외 범위: 기관 실신청, 재학습, 프론트 변경, 추천 모델 개발.

## 검증과 보고

server/에서 다음을 실행한다.

```bash
python -m pytest tests/test_consults.py tests/test_service_requests.py tests/test_cases.py -q
python -m compileall -q app
```

종료 보고는 한국어로 작성한다: (1) 변경 파일과 기능 (2) DB/API 계약 변경 여부 (3) 실제 검증 출력 (4) fake로 대체한 의존성 (5) 실행하지 못한 검증과 이유 (6) 다음 모듈 연결 지점. 구현하지 않은 경로·실제 장비 검증을 완료했다고 쓰지 않는다.
