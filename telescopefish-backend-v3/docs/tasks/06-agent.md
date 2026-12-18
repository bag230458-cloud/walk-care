# 06. AI 추천

- **목표**: 걸음 분류와 규칙으로 후보를 정하고, LLM이 근거가 있는 설명과 질문을 쓴다.
- **먼저 끝나야 할 작업**: 00, 05. 지표는 03이 없어도 테스트 자료로 만들 수 있다.
- **사람이 준비할 것**: 앱 전용 `OPENROUTER_API_KEY`(한도 $2)를 로컬 `.env`에 넣는다.
- **모델**: DeepSeek V4.1 Flash 1214
- **보낼 프롬프트**: [P13](../prompts/P13-server-agent.md). 이 문서와 다르면 P13을 따른다
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/service-matching.md`, `docs/features/05-worker-recommend.md`
  - `docs/api-db-spec.md`의 "POST /agent/ask", "에이전트 도구 정의", "분류와 후보 형식"
  - `web/src/api/matching.ts` (같은 규칙의 화면용 구현. 서버도 같은 결과를 내야 한다), `web/src/api/types.ts`의 `AgentRun`
- **수정 가능**: `server/app/agent/**`, `server/tests/test_agent.py`

## 만들 것

1. 분류와 후보 나누기: `matching.ts`를 파이썬으로 옮긴다. 규칙은 `data/service-matching.json`에서 읽는다. 걸음새 축은 `gait_changed`를 쓰고, `null`이면 '걸음새 미확인'으로 둔다. `trend`가 급락이나 점진 하락이면 7일 중앙값과 관계없이 '걸음 줄어듦'이다. `matching.ts`는 아직 예전 기준이므로 `docs/gait-signals.md`와 다르면 문서를 따른다.
2. `POST /agent/ask`: 도구 3종을 정해진 순서로 부르고, LLM은 후보 안에서 이유, 요약, 질문만 쓴다.
3. 걸러내기: 후보에 없는 ID, `cited_from`이 없는 추천, "받을 수 있습니다" 같은 자격 확정 문장을 서버가 버린다.
4. LLM이 18초 안에 답하지 않거나 오류가 나면 규칙 결과만 돌려준다.
5. `reclassify()`: LLM 없이 후보를 다시 나누고 `cases.facts`, `cases.need_type`, 마지막 실행 결과를 갱신한다.
6. `agent_runs` 저장. 같은 케이스에 질문 없이 다시 요청하면 측정값과 세 가지 답, 방향이 바뀌지 않은 한 저장한 결과를 돌려준다. LLM이 실패한 실행은 다시 쓰지 않는다.

LLM 호출은 `server/app/agent/llm.py` 한 곳에만 둔다. 모델 이름은 환경변수 `AGENT_MODEL`로 바꾸고, 출력 길이를 제한하고, 추론은 낮게 둔다. 테스트는 가짜 LLM으로 하고 실제 호출은 `AGENT_LIVE=1`일 때만 한다.

**LLM에 보내는 것은 가명, 나이대, 동, 분류 결과와 근거, 가상 이력뿐이다.** 보호자 메모를 보낼 때는 전화번호와 주민등록번호 모양을 먼저 지운다.

## 하지 않을 것

`PATCH /cases/{id}` 경로 자체(08에서 만들고 `reclassify()`를 부른다), 화면.

## 확인

```bash
cd server && python -m pytest tests/test_agent.py -q
```

- [ ] 걸음새가 달라진 대상자와 그대로인 대상자의 방향과 후보가 다르다.
- [ ] 이미 이용 중인 서비스는 `excluded`이고, 이용 여부를 모르는 서비스는 `needs_check`다.
- [ ] 장기요양등급 답에 따라 재가급여와 노인맞춤돌봄이 서로 바뀐다. LLM은 부르지 않는다.
- [ ] 가짜 LLM이 없는 서비스를 추천하면 응답에서 빠진다.
- [ ] LLM이 멈춰도 20초 안에 규칙 결과가 온다.
- [ ] LLM에 보낸 내용에 이름, 연락처, 좌표가 없다.
- [ ] 유효한 기록이 5일 미만이면 분류하지 않는다.
