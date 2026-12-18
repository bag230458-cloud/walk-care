# 08. 케이스와 안부 확인

- **목표**: 케이스 생성과 조회, 안부 요청과 응답, 무응답 시 자동 넘김을 만든다.
- **먼저 끝나야 할 작업**: 00
- **모델**: Sonnet 5.5 (상태 전환이 얽혀 있음)
- **읽을 문서**
  - `docs/gait-signals.md` 4장 (자동 요청과 마감의 기준)
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/features/04-worker-cases.md`의 "케이스 상태", D1~D3, D7, `docs/features/08-guardian-app.md`
  - `docs/features/01-common.md`의 A4 문구 표
  - `docs/api-db-spec.md`의 "안부 요청과 응답", "화면이 쓰는 나머지 응답 형식"의 `/cases`·`/checkins`, "기능 명세에 맞춰 추가한 API", "판정·케이스" 테이블
- **수정 가능**: `server/app/cases/**`, `server/tests/test_cases.py`

## 만들 것

1. `ensure_case()`: 열린 케이스가 있으면 그 id를 돌려준다. 동시에 불러도 하나만 생기게 DB 제약으로 막는다. 보호자가 없거나 보호자 알림 동의가 없으면 이유를 남기고 `escalated`로 만든다. **점수로는 건너뛰지 않는다.** `posture`, `edge_alert`, `sudden_drop`이면 같은 트랜잭션에서 보호자 요청까지 만든다. 이미 열린 케이스면 `reasons`에 더하고, 답을 기다리는 중이거나 담당자가 보고 있으면 새 요청을 보내지 않는다.
2. `GET /cases`, `GET /cases/{id}`. 상담, 연계, 마지막 추천은 해당 테이블에서 읽기만 한다.
3. `PATCH /cases/{id}`: `{facts}`와 `{need_type}`은 `agent.service.reclassify()`로 넘긴다. `{status: "closed", outcome}`은 09에서 채운다.
4. `POST /cases/{id}/checkins`, `GET /checkins`, `POST /checkins/{id}/answer`.
5. 마감은 환경변수 `CHECKIN_DEADLINE_S`(시연 30)로 정한다. 주기 작업(2초): 마감이 지난 요청을 `no_answer`로 닫고 케이스를 `escalated`로 넘긴다. 늦은 답은 `late_*` 컬럼에 따로 저장한다.
6. `cancel_pending_checkins()`: 기다리던 요청을 `cancelled`로 닫고 케이스를 `escalated`로 넘긴다.
7. 상태가 바뀌는 곳마다 `notify()`를 부른다. 문구는 A4 표를 그대로 쓴다.

상태를 바꾸는 코드는 함수 하나에 모은다. 허용하지 않는 전환은 409다.

## 하지 않을 것

상담 저장, 연계 갱신, 종결, 알림 저장과 푸시, 화면.

## 확인

```bash
cd server && python -m pytest tests/test_cases.py -q
```

- [ ] 같은 사람에게 `ensure_case()`를 동시에 여러 번 불러도 열린 케이스가 하나다.
- [ ] 80점 이상이어도 보호자가 있으면 보호자에게 먼저 요청이 간다.
- [ ] 보호자가 없거나 동의가 없으면 처음부터 `escalated`이고 이유가 남는다.
- [ ] `posture`가 연달아 들어와도 요청은 하나이고 마감이 늘어나지 않는다.
- [ ] 답을 기다리는 동안 새 요청을 보내면 409다.
- [ ] `needs_help`와 `no_contact`는 `escalated`로, `ok`는 `checking`에 둔다.
- [ ] `consulting` 중에 안부를 다시 물어도 상태가 그대로다.
- [ ] 마감이 지나면 5초 안에 자동으로 넘어간다. 그 뒤에 온 답은 한 번만 따로 저장되고 상태는 그대로다.
- [ ] 다른 어르신의 안부 요청은 조회도 응답도 되지 않는다.
