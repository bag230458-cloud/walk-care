# B06. 공공데이터 캐시·RAG 서비스 추천 — DeepSeek 구현 프롬프트

너는 이 저장소의 Python/FastAPI/PostgreSQL 백엔드 개발자다. 이번 세션은 B06 하나만 구현한다. 먼저 `CLAUDE.md`를 끝까지 읽고, `docs/backend/README.md`, `docs/backend/database-design.md`, `docs/backend/modules/06-public-rag.md`를 읽는다. 저장소 루트 PDF/HWP와 비공개 계획서는 열거나 외부로 보내지 않는다.

사용자 결정: 현재 시험용 프론트 코드보다 **docs의 최신 프론트 요구사항**을 기준으로 백엔드를 만든다. AI 추천은 공공 원문 검색 기반 RAG다. 기존 API 경로·필드를 임의로 바꾸지 않는다. RAG는 BM25 검색 청크를 실제 LLM 입력에 넣는 것이 필수이며 이 단계에 벡터 DB나 임베딩 API를 추가하지 않는다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 선행 조건

B01, B02, B03, B05. RAG DB는 B01이 먼저 생성한다.

선행 테스트와 현재 파일을 먼저 확인한다. 이미 구현된 부분을 덮어쓰지 말고 필요한 차이만 구현한다. 06:00 이후 신규 기능 금지 등 프로젝트 실행 일정에 해당하면 명시적으로 보고하고 구현을 강행하지 않는다. 이 파일은 구현을 실행하라는 요청을 받은 세션에만 전달한다.

## 필수 참고 자료

- `docs/backend/database-design.md 4-4·5장 전체`
- `docs/prompts/P12-server-public-data.md`
- `docs/prompts/P13-server-agent.md(이전 규칙·검증 참고, 검색 없는 생성 부분은 새 RAG 요구로 대체)`
- `docs/prompts/P21-web-plan-data.md, P23-web-plan-worker.md, P24-web-plan-cases.md`
- `docs/features/05-worker-recommend.md`
- `docs/service-matching.md`
- `data/service-matching.json, data/public-samples.json, data/place-samples.json`
- `docs/api-db-spec.md의 공공데이터·agent 응답`

작업서의 모든 인수 기준까지 읽는다. 문서가 길다는 이유로 mock 데이터를 복사하거나 테스트 없이 끝내지 않는다.

## 수정 가능 범위

server/app/welfare/**, server/app/agent/**, server/app/rag/**, server/tests/test_welfare.py, server/tests/test_agent.py, server/tests/test_rag.py, server/tests/fixtures/rag/**, data/samples/**

다른 세션도 작업할 수 있으므로 남의 변경을 되돌리지 않는다. 범위 밖의 소스·API 수정이 필요하면 필요한 파일·이유·영향을 보고한다. 프론트 파일은 수정하지 않는다.

## 이번에 만들 것

1. 중앙·지자체 서비스, 제공기관, 시설, 급식소, 한파/폭염 원천을 수집해 DB 캐시로 변환한다. URL·파라미터는 기존 P12와 원천 공식 문서로 확인한다. 중앙 API 하루100건 한도를 지키며 테스트는 샘플만 쓴다.
2. 원천 캐시와 RAG 문서/청크를 동기화한다. 이름·요약·지원대상·선정기준·내용·신청방법 원문을 필드별로 나누고 content hash로 중복을 막는다. 상세 원문 없는 서비스의 target/criteria/eligibility는 null이다.
3. 최대800자·overlap100자 청크와 공백+한글2/3-gram 토큰을 버전과 저장한다. BM25(k1=1.5,b=0.75)로 후보·지역에 한정해 근거 top8을 찾는다. 벡터 DB와 임베딩 API는 도입하지 않는다. 검색된 청크를 LLM 문맥에 실제 포함해야 RAG 완료다.
4. 도구는 search_welfare_services→get_service_detail→search_nearby_places 세 종류를 유지한다. 검색은 첫 도구 안에서 수행한다. 시설은 동 중심 거리순, 좌표 없으면 null, 무료급식소는 mobility/outing에서 3km 안 최대3곳과 타구 이용 확인 문구다.
5. 분류는 source가 맞는 지표와 gait_changed를 사용한다. blocked/few_days/no_signal, gait 미확인, need_type 선택, 안전 서비스·three facts·기존 이용 여부 규칙을 지킨다. RAG 순위로 first/check/excluded나 화면 거리순을 바꾸지 않는다.
6. LLM 입력은 비식별 사실+허용 후보+조회한 원문 청크와 ID다. 설명·요약·질문만 생성하게 하고 청크 ID와 후보 ID를 검증한다. 출처 없는 항목, 없는 ID, 다른 서비스 근거, 자격 확정 문장은 버린다.
7. 근거가 없으면 생성하지 않는다. LLM 절대 마감18초, 키 없음/timeout/invalid면 기존 llm 상태와 answer:null/note를 반환하고 규칙 결과는 유지한다. 실패를 llm:ok로 표시하지 않는다.
8. agent_runs와 rag_retrievals에 query·검색 버전·corpus_hash·검색 ID/점수·인용 원문 스냅샷을 함께 저장한다. 원문 변경 후에도 과거 추천 근거를 재현할 수 있어야 한다.
9. 질문 없는 동일 입력+동일 corpus/조회 메타데이터+llm:ok만 재사용한다. question은 기존 후보 안의 설명만 바꾸고 ID·그룹은 바꾸지 않는다. facts/need_type PATCH는 LLM 없는 reclassify로 갱신한다.
10. 공개 응답은 프론트의 AgentRun 필드와 cited_from을 유지하고 RAG 내부 메타데이터는 DB 기록으로 둔다. /cases last_run에도 같은 응답을 제공한다. empty_sources를 sample/live 출처와 함께 정확히 표시한다.

## API

- `GET /welfare/services`
- `GET /welfare/services/{service_id}`
- `GET /places/nearby`
- `GET /weather/alerts`
- `POST /admin/cache/refresh`
- `POST /agent/ask`

요청과 응답 JSON, null 허용, 역할, 에러, 상태전이는 API 명세에서 직접 확인한다. 목록 기본50개, 공통 error 포맷, KST ISO8601, source 분리, 동의/대상자 접근 확인을 적용한다. 보호자에게 걸음·점수·상담·정확한 위치를 주지 않는다.

### v3 추가 구현·검증

- 원천 캐시의 fetched_at과 DB updated_at을 구분한다. 같은 내용 재색인으로 청크를 늘리지 않고, 실제로 바뀐 조회 메타데이터는 반영한다.
- 동 중심과 공개 시설 좌표로 직선거리를 계산한다. 요청마다 카카오 API를 호출하거나 상세 주소를 새로 수집하지 않는다.
- RAG는 BM25 기반이며 pgvector·임베딩 API를 새로 넣지 않는다. 검색된 근거·snapshot과 기존 cited_from을 모두 유지한다.

## 꼭 입증할 결과

- [ ] 실제 외부 API 없이 캐시 조회·출처·실패 시 sample 대체와 기존 데이터 보존을 검증한다.
- [ ] 한국어 식사/외출/방문요양/사회적 고립 질의의 정답 청크 목록을 fixture로 고정하고 Recall@5·상위 결과를 측정한다. 데모 fixture의 모든 필수 질의에서 기대 청크가 top5 안에 있어야 한다.
- [ ] 동일 원문 재색인 무증가·변경 버전·과거 인용 유지·지역 밖/후보 밖 근거 제외를 검증한다.
- [ ] 가짜 LLM이 받은 본문에 실제 검색 청크가 있고, 없는 ID·다른 서비스 인용·원문 속 지시문·자격 확정을 거부한다.
- [ ] 키 없음/빈 코퍼스/18초 초과 시 fallback, 질문·facts 변경과 corpus 변경의 캐시 무효화를 검증한다.
- [ ] A 이미 이용 중/B 이용 여부 모름, B 이틀 급락, 소득 no는 check, 장기요양 yes/no 재분류를 검증한다.

## 개발 규칙

- Python, FastAPI, psycopg3, SQL 마이그레이션을 사용한다. ORM과 새 패키지는 임의로 추가하지 않는다. B01은 기존 서버 작업서에서 허용한 FastAPI·uvicorn·psycopg·numpy·httpx·pywebpush 및 테스트 도구만 버전을 고정한다.
- 테스트는 실제 PostgreSQL의 독립 스키마를 사용한다. 외부 API·LLM·Push는 fake로 대체하고 실제 호출 성공이라고 보고하지 않는다.
- 관련 동작을 검증하는 테스트를 만들고 최소 구현→검증 순서로 진행한다. 테스트 기대값을 바꿔 실패를 숨기지 않는다.
- secrets·로그인 비밀번호·원문 사업계획서·실제 대상자 개인정보를 코드나 출력에 넣지 않는다.
- 서브에이전트를 띄우지 않는다. 커밋·푸시하지 않는다. 같은 오류를 두 번 고쳐도 해결하지 못하면 그 오류와 재현 방법을 보고한다.
- 이번 제외 범위: 후보 밖 자유 추천, 자격 자동 판정, 개인정보 임베딩, 새 벡터 DB·프레임워크, 프론트 변경.

## 검증과 보고

server/에서 다음을 실행한다.

```bash
python -m pytest tests/test_welfare.py tests/test_rag.py tests/test_agent.py -q
python -m compileall -q app
```

종료 보고는 한국어로 작성한다: (1) 변경 파일과 기능 (2) DB/API 계약 변경 여부 (3) 실제 검증 출력 (4) fake로 대체한 의존성 (5) 실행하지 못한 검증과 이유 (6) 다음 모듈 연결 지점. 구현하지 않은 경로·실제 장비 검증을 완료했다고 쓰지 않는다.
