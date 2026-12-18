# B02. 대상자·프론트 조회 API — DeepSeek 구현 프롬프트

너는 이 저장소의 Python/FastAPI/PostgreSQL 백엔드 개발자다. 이번 세션은 B02 하나만 구현한다. 먼저 `CLAUDE.md`를 끝까지 읽고, `docs/backend/README.md`, `docs/backend/database-design.md`, `docs/backend/modules/02-elder-queries.md`를 읽는다. 저장소 루트 PDF/HWP와 비공개 계획서는 열거나 외부로 보내지 않는다.

사용자 결정: 현재 시험용 프론트 코드보다 **docs의 최신 프론트 요구사항**을 기준으로 백엔드를 만든다. AI 추천은 공공 원문 검색 기반 RAG다. 기존 API 경로·필드를 임의로 바꾸지 않는다. RAG는 BM25 검색 청크를 실제 LLM 입력에 넣는 것이 필수이며 이 단계에 벡터 DB나 임베딩 API를 추가하지 않는다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 선행 조건

B01. 지표·케이스가 아직 없을 때는 null/빈 목록을 반환하며 B05/B03 연결 뒤 다시 검증한다.

선행 테스트와 현재 파일을 먼저 확인한다. 이미 구현된 부분을 덮어쓰지 말고 필요한 차이만 구현한다. 06:00 이후 신규 기능 금지 등 프로젝트 실행 일정에 해당하면 명시적으로 보고하고 구현을 강행하지 않는다. 이 파일은 구현을 실행하라는 요청을 받은 세션에만 전달한다.

## 필수 참고 자료

- `docs/prompts/P11-web-worker.md`
- `docs/prompts/P21-web-plan-data.md`
- `docs/prompts/P22-web-plan-family.md`
- `docs/prompts/P23-web-plan-worker.md`
- `docs/features/02-worker-elders.md, 03-worker-detail.md, 07-worker-map.md, 08-guardian-app.md, 09-elder-app.md`
- `docs/api-db-spec.md의 대상자·내 정보·동별 집계 응답`

작업서의 모든 인수 기준까지 읽는다. 문서가 길다는 이유로 mock 데이터를 복사하거나 테스트 없이 끝내지 않는다.

## 수정 가능 범위

server/app/elders/**, server/tests/test_elders.py, server/tests/test_front_contract.py

다른 세션도 작업할 수 있으므로 남의 변경을 되돌리지 않는다. 범위 밖의 소스·API 수정이 필요하면 필요한 파일·이유·영향을 보고한다. 프론트 파일은 수정하지 않는다.

## 이번에 만들 것

1. collection_status(conn,elder_id)와 selected_source(conn,elder_id)를 한 곳에서 구현한다. withdrawn/virtual/none/ok/stale과 최근 수신 시각을 판정한다. 가상 기록을 통신 끊김으로 보지 않는다.
2. 출처 선택은 DB 설계 7장 기준이다. 목록·일별·점수·기준선이 같은 선택 출처를 쓰도록 B05가 호출할 함수를 제공한다. 수신이 끊겼다고 다른 출처로 자동 교체하지 않는다.
3. 목록은 담당·지역 필터, 기본 50개와 cursor, 미확인 SOS 우선→점수 내림차순→id로 결정한다. 점수·기기가 없으면 null과 이유를 주고 값이나 received_at을 조작하지 않는다.
4. 상세는 동의·보호자 관계·가상 이력·open_case_id·last_report·sos를 명세대로 제공하고 access_logs를 남긴다. 정확한 위치나 연락처를 추가하지 않는다.
5. 보호자 /me/elders는 연결과 guardian_alert 동의를 확인하고 activity/source/last_recorded_at/last_report/sos만 투영한다. 점수·걸음 수·상담을 응답에 넣지 않는다.
6. 어르신 /me/today는 자기 오늘(KST) 걸음·좌우 연결 상태·대기 안부·last_report를 준다. 등록하지 않은 발은 null, 수신 끊긴 발은 false로 구분한다.
7. 동별 집계는 수집 상태 ok/virtual이고 점수가 있는 대상자만 high/watch/low에 센다. 나머지는 unscored에만 센다. lat/lng는 동 중심이고 개인 위치가 아니다.
8. last_report는 오늘 일반 상태, SOS는 미확인일 때 날짜가 바뀌어도 유지한다. 같은 시각의 최신 행은 id로 결정한다. case consulting/closed가 되면 sos.seen=true다.

## API

- `GET /elders`
- `GET /elders/{id}`
- `GET /map/risk`
- `GET /me/today`
- `GET /me/elders`

요청과 응답 JSON, null 허용, 역할, 에러, 상태전이는 API 명세에서 직접 확인한다. 목록 기본50개, 공통 error 포맷, KST ISO8601, source 분리, 동의/대상자 접근 확인을 적용한다. 보호자에게 걸음·점수·상담·정확한 위치를 주지 않는다.

### v3 추가 구현·검증

- updated_at을 응답에 임의 노출하거나 updated_since를 새로 받지 않는다. 기존 전체 폴링·정렬·역할별 필드 투영을 유지한다.
- `docs/backend/data-quality.md`에 따라 수집 끊김·하루 유효성·가상 이력을 구분한다. coverage_pct를 지어내지 않는다.

## 꼭 입증할 결과

- [ ] 남의 대상자는 목록에 없고 직접 조회는 403, 보호자에게 worker 필드가 섞이지 않는다.
- [ ] 기록 없는 날과 점수 없음은 null이며, virtual을 stale로 처리하지 않는다.
- [ ] 동별 모든 집계의 합은 목록 대상자 수와 같고 stale 점수가 high에 포함되지 않는다.
- [ ] SOS 우선 정렬과 날짜 경계·동의 철회·학습 전 응답을 프론트 계약 테스트로 검증한다.

## 개발 규칙

- Python, FastAPI, psycopg3, SQL 마이그레이션을 사용한다. ORM과 새 패키지는 임의로 추가하지 않는다. B01은 기존 서버 작업서에서 허용한 FastAPI·uvicorn·psycopg·numpy·httpx·pywebpush 및 테스트 도구만 버전을 고정한다.
- 테스트는 실제 PostgreSQL의 독립 스키마를 사용한다. 외부 API·LLM·Push는 fake로 대체하고 실제 호출 성공이라고 보고하지 않는다.
- 관련 동작을 검증하는 테스트를 만들고 최소 구현→검증 순서로 진행한다. 테스트 기대값을 바꿔 실패를 숨기지 않는다.
- secrets·로그인 비밀번호·원문 사업계획서·실제 대상자 개인정보를 코드나 출력에 넣지 않는다.
- 서브에이전트를 띄우지 않는다. 커밋·푸시하지 않는다. 같은 오류를 두 번 고쳐도 해결하지 못하면 그 오류와 재현 방법을 보고한다.
- 이번 제외 범위: 지표 계산·상태 보고 저장·동의 변경·추천·지도 타일·프론트 코드 수정.

## 검증과 보고

server/에서 다음을 실행한다.

```bash
python -m pytest tests/test_elders.py tests/test_front_contract.py -q
python -m compileall -q app
```

종료 보고는 한국어로 작성한다: (1) 변경 파일과 기능 (2) DB/API 계약 변경 여부 (3) 실제 검증 출력 (4) fake로 대체한 의존성 (5) 실행하지 못한 검증과 이유 (6) 다음 모듈 연결 지점. 구현하지 않은 경로·실제 장비 검증을 완료했다고 쓰지 않는다.
