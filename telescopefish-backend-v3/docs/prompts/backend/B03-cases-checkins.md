# B03. 케이스·안부·자동 이관·긴급 요청 — DeepSeek 구현 프롬프트

너는 이 저장소의 Python/FastAPI/PostgreSQL 백엔드 개발자다. 이번 세션은 B03 하나만 구현한다. 먼저 `CLAUDE.md`를 끝까지 읽고, `docs/backend/README.md`, `docs/backend/database-design.md`, `docs/backend/modules/03-cases-checkins.md`를 읽는다. 저장소 루트 PDF/HWP와 비공개 계획서는 열거나 외부로 보내지 않는다.

사용자 결정: 현재 시험용 프론트 코드보다 **docs의 최신 프론트 요구사항**을 기준으로 백엔드를 만든다. AI 추천은 공공 원문 검색 기반 RAG다. 기존 API 경로·필드를 임의로 바꾸지 않는다. RAG는 BM25 검색 청크를 실제 LLM 입력에 넣는 것이 필수이며 이 단계에 벡터 DB나 임베딩 API를 추가하지 않는다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 선행 조건

B01, B02. 알림은 B01 공통 인터페이스를 테스트에서 대체하고 B07에서 실제 연결한다.

선행 테스트와 현재 파일을 먼저 확인한다. 이미 구현된 부분을 덮어쓰지 말고 필요한 차이만 구현한다. 06:00 이후 신규 기능 금지 등 프로젝트 실행 일정에 해당하면 명시적으로 보고하고 구현을 강행하지 않는다. 이 파일은 구현을 실행하라는 요청을 받은 세션에만 전달한다.

## 필수 참고 자료

- `docs/prompts/P10-web-family.md`
- `docs/prompts/P15-web-cases.md의 케이스·안부`
- `docs/prompts/P21-web-plan-data.md의 SOS`
- `docs/prompts/P24-web-plan-cases.md의 긴급 케이스`
- `docs/gait-signals.md 4장`
- `docs/features/04-worker-cases.md, 08-guardian-app.md`
- `docs/api-db-spec.md의 안부·늦은 답·SOS`

작업서의 모든 인수 기준까지 읽는다. 문서가 길다는 이유로 mock 데이터를 복사하거나 테스트 없이 끝내지 않는다.

## 수정 가능 범위

server/app/cases/**, server/app/reports/**, server/tests/test_cases.py, server/tests/test_reports.py

다른 세션도 작업할 수 있으므로 남의 변경을 되돌리지 않는다. 범위 밖의 소스·API 수정이 필요하면 필요한 파일·이유·영향을 보고한다. 프론트 파일은 수정하지 않는다.

## 이번에 만들 것

1. ensure_case(conn,elder_id,trigger,score_id=None,event_key=None,text=None)를 기존 인자로 구현한다. elders 잠금과 DB UNIQUE로 열린 케이스 하나만 만들고 case_events로 종결된 사건까지 중복을 막는다. reasons는 같은 트랜잭션에서 투영한다.
2. posture/edge_alert/sudden_drop은 보호자에게 자동 요청한다. gradual_decline/threshold는 후보로 두고 복지사가 요청한다. 점수가 높다고 보호자를 건너뛰지 않는다. 보호자 없음·동의 없음만 이유와 함께 바로 이관한다.
3. checkin의 보호자 선택·연결·200자 메모·deadline_s를 검증한다. 서버 기본 CHECKIN_DEADLINE_S=30, 이미 대기 중이면 409다. consulting을 checking으로 되돌리지 않는다.
4. jobs.py 2초 작업으로 마감 요청을 처리하고 서버 시작 때도 실행한다. 답변 경로도 마감을 재검사한다. 같은 잠금 순서 elder→case→checkin으로 경쟁을 처리한다.
5. needs_help/no_contact는 즉시 escalated, ok는 복지사 확인을 기다린다. 마감 후 응답은 200 status=late로 late_*에 한 번만 저장하고 no_answer와 이관을 되돌리지 않는다.
6. GET /checkins는 미응답 items와 가장 최근 종료 요청 last/can_answer_late를 제공한다. worker 상세에서만 requested_by/late_note 등을 제공한다.
7. POST /me/reports의 일반 상태 6개는 보고만 저장한다. sos는 elders 잠금으로 60초 중복을 막고 즉시 이관한다. 안부를 새로 만들지 않고 기존 요청은 남긴다. consulting은 유지하고 뒤늦은 timeout으로 sos 사유를 덮지 않는다.
8. PATCH의 facts/need_type는 B06 reclassify를 호출한다. 누락 필드는 현재 값 유지, need_type:null을 명시했을 때만 측정 결과로 복귀한다. 종결은 B04 서비스에 위임한다. 미완성 의존 기능을 성공처럼 반환하지 않는다.
9. 상태 변경은 cases.service.transition_case 함수 한 곳으로 모아 B04/B07도 사용하게 한다. 허용되지 않은 전환과 종결한 케이스 수정은 409다.

## API

- `GET /cases`
- `GET /cases/{id}`
- `PATCH /cases/{id}`
- `POST /cases/{id}/checkins`
- `GET /checkins`
- `POST /checkins/{id}/answer`
- `POST /me/reports`

요청과 응답 JSON, null 허용, 역할, 에러, 상태전이는 API 명세에서 직접 확인한다. 목록 기본50개, 공통 error 포맷, KST ISO8601, source 분리, 동의/대상자 접근 확인을 적용한다. 보호자에게 걸음·점수·상담·정확한 위치를 주지 않는다.

### v3 추가 구현·검증

- 케이스·응답·이관 변경 뒤 updated_at은 DB가 갱신한다. 마감시각·사건시각과 수정시각을 혼용하지 않는다.
- high_score로 보호자를 건너뛰는 분기를 만들지 않는다. 현재의 no_answer/needs_help/no_contact와 late_* 이름을 유지한다.

## 꼭 입증할 결과

- [ ] 동시 ensure_case·SOS·정규/마감 응답 경쟁 테스트를 실제 PostgreSQL 독립 연결로 실행한다.
- [ ] 80점 이상도 보호자 먼저, 보호자 없음/동의 없음만 skipped_guardian=true다.
- [ ] 브라우저 요청이 없어도 마감 후 5초 안에 이관되고 늦은 답은 한 번만 저장된다.
- [ ] 일반 보고는 점수·케이스를 바꾸지 않으며 SOS는 60초 중복 없음·미확인 유지·기존 안부 유지다.
- [ ] 남의 요청 조회/응답, 중복 답, 종결 뒤 답은 거부한다.

## 개발 규칙

- Python, FastAPI, psycopg3, SQL 마이그레이션을 사용한다. ORM과 새 패키지는 임의로 추가하지 않는다. B01은 기존 서버 작업서에서 허용한 FastAPI·uvicorn·psycopg·numpy·httpx·pywebpush 및 테스트 도구만 버전을 고정한다.
- 테스트는 실제 PostgreSQL의 독립 스키마를 사용한다. 외부 API·LLM·Push는 fake로 대체하고 실제 호출 성공이라고 보고하지 않는다.
- 관련 동작을 검증하는 테스트를 만들고 최소 구현→검증 순서로 진행한다. 테스트 기대값을 바꿔 실패를 숨기지 않는다.
- secrets·로그인 비밀번호·원문 사업계획서·실제 대상자 개인정보를 코드나 출력에 넣지 않는다.
- 서브에이전트를 띄우지 않는다. 커밋·푸시하지 않는다. 같은 오류를 두 번 고쳐도 해결하지 못하면 그 오류와 재현 방법을 보고한다.
- 이번 제외 범위: 상담·연계 실제 저장, LLM·RAG 실제 구현, Push 전송, 프론트 수정.

## 검증과 보고

server/에서 다음을 실행한다.

```bash
python -m pytest tests/test_cases.py tests/test_reports.py -q
python -m compileall -q app
```

종료 보고는 한국어로 작성한다: (1) 변경 파일과 기능 (2) DB/API 계약 변경 여부 (3) 실제 검증 출력 (4) fake로 대체한 의존성 (5) 실행하지 못한 검증과 이유 (6) 다음 모듈 연결 지점. 구현하지 않은 경로·실제 장비 검증을 완료했다고 쓰지 않는다.
