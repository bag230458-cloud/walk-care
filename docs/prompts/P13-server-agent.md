# P13. 서버: 걸음 분류와 AI 맞춤 추천

## 1. 너의 역할과 이번 작업

너는 LLM을 서비스에 안전하게 붙여 본 백엔드 개발자다. 복지사가 케이스 화면에서 '지원 찾기'를 누르면 다음 세 단계로 답하는 `POST /agent/ask`를 만든다.

| 단계 | 하는 일 | 누가 |
| --- | --- | --- |
| 1. 걸음 분류 | 걸음이 줄었는지 × 걸음새가 평소와 달라졌는지로 네 방향 중 하나 | 규칙 (서버가 저장한 판정을 읽기만 함) |
| 2. 후보 찾기 | 방향에 맞는 서비스와 중구 시설을 공공데이터 캐시에서 찾고, 세 가지 사실로 '먼저 제안 / 확인한 뒤 제안 / 이번 제안에서 제외'로 나눔 | 규칙 `data/service-matching.json` |
| 3. 설명 | 왜 이 지원인지 한 줄씩, 상담 때 물을 말 | LLM. **2단계 후보 안에서만** |

틀리면 안 되는 것은 세 가지다. 후보에 없는 서비스를 추천하지 않는다. "받을 수 있습니다"처럼 자격을 확정하는 말을 하지 않는다. 이름·연락처·좌표를 LLM에 보내지 않는다. LLM이 멈추거나 이상한 답을 해도 규칙 결과는 20초 안에 나와야 한다.

## 2. 먼저 읽을 파일

1. `docs/service-matching.md` 전체. **분류와 후보 규칙의 기준이다**
2. `docs/features/05-worker-recommend.md`의 E1, E2
3. `docs/api-db-spec.md`의 "POST /agent/ask", "에이전트 도구 정의", "분류와 후보 형식", `agent_runs`·`cases` 테이블
4. `docs/gait-signals.md` 1장과 4장 끝 (걸음 감소 판정의 뜻)
5. `docs/tasks/README.md`의 "서버 공통 약속", `docs/tasks/06-agent.md`
6. `data/service-matching.json`, `web/src/api/matching.ts`(화면용 같은 규칙), `web/src/api/types.ts`의 `AgentRun`
7. `server/app/welfare/service.py`의 조회 함수 4개, `server/app/core/**`

`matching.ts`는 아직 예전 기준(공개 자료 모델 점수)이다. `docs/gait-signals.md`, `docs/service-matching.md`와 다르면 **문서를 따르고**, 다르게 한 곳을 보고한다.

저장소 루트의 PDF와 HWP 파일은 열지 않는다. `.env` 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

`server/app/agent/**` (`classify.py`, `match.py`, `llm.py`, `service.py`, `router.py`), `server/tests/test_agent.py`. 다른 모듈을 고쳐야 하면 멈추고 알린다.

## 4. 1단계: 걸음 분류 `classify(inputs) -> dict`

**DB와 시계를 쓰지 않는 순수 함수**로 만든다. 입력은 `service.py`가 DB에서 모아 준다.

| 입력 | 어디서 |
| --- | --- |
| `trend`, `change_date`, 기준선 걸음 | 최신 `care_scores`와 `baselines` (분석 모듈이 저장한 값. 여기서 다시 판정하지 않는다) |
| 최근 유효일 목록 `[{date, steps, gait_changed, still_max_min}]` | `daily_metrics`, 같은 `source`만 |
| `collection_status` | `GET /elders`와 같은 수신 상태 (`elders.service`에 함수가 있으면 그것을 부른다) |
| `virtual_history` | `elders.virtual_history` |

규칙 (순서대로):

1. 유효일이 5일보다 적거나, `collection_status`가 `ok`·`virtual`이 아니면 분류하지 않는다. `type`과 `measured`는 `null`, `blocked: "few_days" | "no_signal"`. 후보도 만들지 않는다.
2. **걸음 줄어듦**: `trend`가 `sudden_drop`이나 `gradual_decline`이면 참. `stable`일 때만 최근 7유효일 중앙값이 기준선보다 20% 이상 적은지 본다.
3. **걸음새 달라짐**: 유효일 중 `gait_changed`가 `null`이 아닌 마지막 날의 값. `change_date`가 있으면 그날 이후만 본다. 그런 날이 없으면 **`null`(미확인)**이다. `false`로 치지 않는다.
4. 방향: 줄어듦×달라짐 = `mobility`, 줄어듦×그대로 = `outing`, 그대로×달라짐 = `unstable`, 그대로×그대로 = `steady`. 걸음새가 `null`이면 `measured: null`이고 복지사가 `need_type`을 고르기 전에는 후보를 만들지 않는다.
5. **안전 표시**: 마지막 유효일의 `still_max_min`이 180분 이상이고 기준선 기간 중앙값보다 50% 넘게 길면 `safety: true`.
6. `signals`: 화면에 평소 값과 최근 값을 나란히 보여 줄 목록. 걸음 수는 `before`가 기준선, `after`가 비교 값이다. 비교 값은 급락이면 `change_date`부터의 중앙값, 아니면 최근 7유효일 중앙값이며, `period_label`에 `최근 2일`, `최근 7일`처럼 실제 기간을 적는다.
7. `label`, `direction`은 `data/service-matching.json`의 문구를 쓴다. 문구에 '불안정', '위험', '낙상'이 있으면 쓰지 말고 보고한다.

## 5. 2단계: 후보 `match(classification, facts, need_type, virtual_history, catalog) -> dict`

역시 순수 함수다. `catalog`는 3장의 도구 결과다.

- 방향은 `need_type`이 있으면 그것, 없으면 `measured`. 둘이 다르면 `agrees: false`.
- 방향별 서비스와 시설 종류는 `data/service-matching.json`에서 읽는다. 코드에 서비스 ID를 쓰지 않는다.
- `facts`는 `ltc_grade`, `lives_alone`, `low_income`, 값은 `yes` / `no` / `unknown`. 기본은 모두 `unknown`.
- 나누는 규칙은 `docs/service-matching.md`의 "세 가지 확인으로 좁히기" 표 그대로다. 모두 맞으면 `first`, 모르는 것이 있으면 `check`, 어긋나면 `excluded`이고 `group_reason`에 이유를 쓴다(예: "장기요양등급이 있으면 노인맞춤돌봄과 함께 이용할 수 없습니다").
- `virtual_history`에서 `using`인 서비스는 `excluded`, 이유 "이미 이용 중(시연용 가상 이력)". 이름이 같은지로 맞춘다. `unknown`이거나 이력에 없으면 `usage: "needs_check"`, `using`이면 `"using"`.
- `safety`가 참이면 응급안전안심서비스(`WLF00001093`이 규칙 파일에 있으면)를 `first`·`check` 중 맨 앞에 둔다.
- 시설은 `extra.kind_code`로 묶어 `facility_group`과 `subtype`을 붙인다. 순위를 매기지 않는다. `distance_m`이 `null`이면 그대로 둔다.
- 무료급식소가 후보에 있으면 "급식소는 직접 찾아가는 곳이며 배달이 아닙니다"를 `group_reason`에 붙인다.
- `questions`: 규칙 파일의 방향별 질문을 그대로 쓴다.

## 6. 도구 호출 순서

도구는 **서버가 정해진 순서로 부른다.** LLM에게 도구를 고르게 하지 않는다(호출 비용과 시간을 줄이고, 근거를 서버가 보장하기 위해서다).

1. `search_welfare_services` → `welfare.service.search_services(conn, region_code=elder.region_code, target="노인", keywords=방향별 키워드)` 
2. `get_service_detail` → 후보 서비스마다 `welfare.service.get_service(conn, service_id)`
3. `search_nearby_places` → `welfare.service.search_places(conn, lat=elder.lat, lng=elder.lng, radius_m=1500, types=방향별 종류)`

- 각 호출을 `tool_calls`에 `{tool, result_count, fetched_at}`으로 남긴다.
- 추천 하나마다 `cited_from: {tool, fetched_at}`을 붙인다. 서비스는 `get_service_detail`, 시설은 `search_nearby_places`다.
- `eligibility`: 상세의 `target` 원문이 있으면 `{text: 원문 그대로, status: "needs_check"}`, 없으면 `null`. 요약으로 대신하지 않는다. `apply`, `contact`, `link`도 상세에 있는 값만 쓰고 지어내지 않는다.
- 캐시에 없는 서비스 ID는 후보에서 빼고 `unconfirmed`에 "○○ 원문을 받지 못함"으로 남긴다.

## 7. 3단계: LLM (`llm.py` 한 곳에만)

- OpenRouter의 OpenAI 호환 API: `POST https://openrouter.ai/api/v1/chat/completions`, `httpx`로 부른다. 키는 `OPENROUTER_API_KEY`, 모델은 `AGENT_MODEL`. 둘 중 하나라도 없으면 부르지 않는다.
- `temperature 0.2`, `max_tokens 700`, 시간 제한 **20초**, 재시도 없음. `response_format`으로 JSON을 요청하고, 지원하지 않는 모델이면 지시문으로 JSON만 쓰게 한다.
- 시스템 지시문은 짧게 쓴다(한국어 10줄 이내): 주어진 후보 ID 안에서만 설명한다, 자격을 판정하지 않는다, 진단·위험·낙상이라는 말을 쓰지 않는다, 지정한 JSON 형식만 쓴다.
- **LLM에 보내는 것은 이것뿐이다**: 가명(`alias`), 나이대(예: `70대 후반`), 동 이름, 분류 결과와 `signals`, 가상 이력 이름과 상태, 후보 `[{id, name, summary, group, group_reason}]`, 복지사 질문(있으면), 보호자 메모(있으면). 이름·연락처·좌표·주소·점수 원본·`reasons[].text`는 보내지 않는다.
- 보호자 메모와 질문은 보내기 전에 전화번호(`0\d{1,2}-?\d{3,4}-?\d{4}`)와 주민등록번호(`\d{6}-?[1-4]\d{6}`) 모양을 `[가림]`으로 바꾼다.
- 기대하는 답: `{"answer": "두세 문장", "reasons": {"<id>": "한 줄"}, "summaries": {"<id>": "한 줄"}, "questions": ["..."]}`.

### 7-1. 서버가 걸러 내는 것

- JSON이 아니거나 형식이 다르면 LLM 결과 전체를 버린다.
- 후보에 없는 ID의 `reasons`, `summaries`는 버린다. LLM이 새 서비스를 더할 수 없다.
- `answer`, `reasons`, `summaries`, `questions`에 `받을 수 있습니다`, `받으실 수 있`, `대상입니다`, `자격이 됩니다`, `해당됩니다`, `낙상`, `진단`, `위험군`이 들어 있으면 그 문장을 버린다. 목록은 `config` 상수로 둔다.
- LLM 결과를 버렸거나 부르지 못했으면 `answer`는 `null`, `llm: "skipped" | "timeout" | "invalid"`, `note: "설명 없이 규칙으로 고른 결과입니다"`. 성공이면 `llm: "ok"`.

## 8. API

### 8-1. `POST /agent/ask` (`worker`)

`{case_id, question?}`. `check_elder()`를 거친다.

- `question`은 200자까지, 앞뒤 빈칸을 자른다. 전화번호나 주민등록번호 모양이 있으면 400 `VALIDATION`과 "이름과 연락처는 적지 마세요". 서버로 보내지 않게 화면에서도 막지만 서버도 막는다.
- 응답은 명세의 `/agent/ask` 형식과 "분류와 후보 형식"을 합친 것이다: `{run_id, answer, llm, note, classification, facts, recommendations, unconfirmed, tool_calls}`. `recommendations[]`는 `kind, source, service_id | place_id, name, reason, summary, basis, group, group_reason, eligibility, apply, contact, link, usage, cited_from`이고 시설은 `facility_group, subtype, distance_m, extra`를 더한다. `reason`·`summary`가 LLM에서 오지 않았으면 규칙 파일의 기본 문장을 쓴다.
- `service_id`·`place_id`와 `cited_from`이 없는 추천은 응답 직전에 한 번 더 걸러 버린다.
- `agent_runs`에 `question, answer, recommendations, unconfirmed, tool_calls, model, classification, facts`를 저장한다.
- 같은 케이스에 `question` 없이 다시 요청했고, 분류 입력(4장 입력의 해시)과 `facts`, `need_type`이 마지막 실행과 같으면 LLM을 부르지 않고 저장한 결과를 돌려준다.

### 8-2. `reclassify(conn, case_id, facts, need_type)`

`PATCH /cases/{id}`가 부른다(경로는 케이스 모듈에 이미 있다). **LLM을 부르지 않는다.**

- `cases.facts`, `cases.need_type`을 저장한다. `need_type`이 `null`이면 측정 결과로 되돌린다.
- 마지막 `agent_runs`의 도구 결과로 5장의 `match()`만 다시 돌려 그 줄의 `recommendations`, `classification`, `facts`를 갱신한다. LLM이 쓴 `reasons`는 ID가 남아 있으면 유지한다.
- 마지막 실행이 없으면 `facts`와 `need_type`만 저장하고 `None`을 돌려준다.
- 바뀐 `last_run`(8-1 응답과 같은 모양)을 돌려준다.

## 9. 시험 (`tests/test_agent.py`)

**실제 LLM을 부르지 않는다.** 가짜 LLM으로 바꿔 시험하고, 실제 호출 시험은 환경변수 `AGENT_LIVE=1`일 때만 돈다. 공공데이터는 `data/samples`로 채운 캐시를 쓴다.

1. 걸음새가 달라진 대상자(`mobility`)와 그대로인 대상자(`outing`)의 방향과 후보가 다르다.
2. **이틀만 급락한 대상자**(평소 28일 `[3400, 3600, 3800, 4000, 4200, 4400, 4600]` × 4, 이어서 1600, 1550, `trend: sudden_drop`)도 걸음 줄어듦이고 후보가 1개 이상이다. `signals`의 기간은 `최근 2일`이다.
3. `gait_changed`가 모두 `null`이면 `measured: null`, 후보 0개. `need_type: "mobility"`를 주면 후보가 나온다.
4. `ltc_grade: yes`면 재가급여가 `first`·`check`이고 노인맞춤돌봄이 `excluded`, `no`면 반대다. 이때 LLM을 부르지 않는다(가짜 LLM 호출 횟수 0).
5. 가상 이력에서 `using`인 서비스는 `excluded`, 이유에 '이미 이용 중'. 이력이 `unknown`이면 `usage: "needs_check"`.
6. 가짜 LLM이 후보에 없는 ID를 설명해도 응답에 그 ID가 없다.
7. 가짜 LLM이 "받을 수 있습니다"를 쓰면 그 문장이 응답에 없다.
8. 가짜 LLM이 25초 동안 멈춰도 20초 안에 규칙 결과가 오고 `llm: "timeout"`이다(시험에서는 시간 제한을 짧게 바꿔 확인한다).
9. 가짜 LLM이 받은 요청 본문 전체에 `lat`, `lng`, 주소 문자열, 보호자 메모 속 전화번호가 없다.
10. 유효일 4일이면 분류하지 않고 `blocked: "few_days"`, 후보 0개.
11. 모든 추천에 `service_id` 또는 `place_id`, 그리고 `cited_from`이 있다.
12. 상세를 받지 못한 서비스의 `eligibility`는 `null`이다.
13. `question`에 `010-1234-5678`이 있으면 400이고 가짜 LLM이 불리지 않는다.
14. 같은 케이스에 질문 없이 두 번 요청하면 두 번째는 가짜 LLM을 부르지 않는다.

실행: `cd server && python -m pytest -q`

## 10. 하지 말 것

- 자격을 판정하거나 '받을 수 있음'을 표시하지 않는다. `eligibility.status`는 항상 `needs_check`다.
- 공개 자료 걸음새 모델(`ml/gait_model.json`, `gait_score`)을 쓰지 않는다.
- LLM에게 도구를 고르게 하거나, 후보 밖의 서비스를 더하게 하지 않는다.
- 화면, `PATCH /cases/{id}` 경로 자체, 공공데이터 수집을 만들지 않는다.
- 새 패키지를 넣지 않는다. 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.
- 시험이 실패하면 기대값이 아니라 구현을 고친다.

## 11. 끝나면 보고할 것

- 시험의 실제 출력, 바꾼 파일
- `matching.ts`와 다르게 한 규칙과 이유
- 이틀 급락 사례(9장 2번)의 방향, 후보 목록과 그룹
- 실제 LLM에 보내는 요청 본문 예시 하나(가명 대상자 기준)와 그 토큰 수 어림
- 확인하지 못한 것
