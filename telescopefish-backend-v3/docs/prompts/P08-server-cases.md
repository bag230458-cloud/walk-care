# P08. 서버 5단계: 케이스와 자동 보호자 요청

## 1. 너의 역할과 이번 작업

너는 상태 전환과 동시성을 꼼꼼히 다루는 백엔드 개발자다. 이 서비스의 중심 흐름을 만든다.

**위험 신호가 생김 → 서버가 자동으로 보호자에게 먼저 묻고 제한 시간을 잼 → 답이 없거나 도움이 필요하면 담당 복지사에게 넘김**

여기서 틀리면 안 되는 것은 세 가지다. 같은 일로 보호자에게 두 번 묻지 않는다. 마감이 지났는데 아무에게도 넘어가지 않는 일이 없다. 늦게 온 답이 사라지지 않는다.

## 2. 먼저 읽을 파일

1. `docs/gait-signals.md` 4장: 어떤 신호를 누가 묻는지
2. `docs/features/04-worker-cases.md`의 "케이스 상태", D1~D3, D7과 `docs/features/08-guardian-app.md`의 H1, H2, H6
3. `docs/api-db-spec.md`의 "안부 요청과 응답", "화면이 쓰는 나머지 응답 형식"의 `/cases`·`/checkins`, "기능 명세에 맞춰 추가한 API", "판정·케이스" 테이블
4. `docs/features/01-common.md`의 A4 문구 표
5. `docs/tasks/README.md`의 "서버 공통 약속", `server/app/core/**`, `server/migrations/001_init.sql`

저장소 루트의 PDF와 HWP 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

`server/app/cases/**`, `server/tests/test_cases.py`. 컬럼이 더 필요하면 멈추고 알린다.

## 4. 상태 전환

상태를 바꾸는 코드는 `_move(conn, case, to, reason=None)` 하나에 모은다. 표에 없는 전환은 409다.

| 지금 | 일어난 일 | 다음 | 같이 할 일 |
| --- | --- | --- | --- |
| 없음 | 위험 신호, 보호자에게 물을 수 있음 | `checking` | 요청을 만들고 보호자에게 알림 |
| 없음 | 어떤 신호든, 보호자에게 물을 수 없음 | `escalated` | `no_guardian` 또는 `no_consent`. 복지사에게 알림 |
| 없음 | `gradual_decline`, `threshold`, `manual`, 물을 수 있음 | `candidate` | 없음 |
| `candidate` | 위험 신호, 또는 복지사가 요청 버튼을 누름 | `checking` | 요청을 만듦 |
| `checking` | 답이 `ok` | `checking` 그대로 | 타이머 끝. 복지사에게 알림. 케이스를 닫지 않는다 |
| `checking` | 답이 `needs_help` / `no_contact` | `escalated` | 마감을 기다리지 않는다. 이유를 남김 |
| `checking` | 마감이 지남 | `escalated` | 요청은 `no_answer`, 이유도 `no_answer` |
| `checking` | 보호자 알림 동의를 철회함 | `escalated` | 요청은 `cancelled`, 이유는 `consent_withdrawn` |
| `escalated`, `consulting` | 새 신호 | 그대로 | `reasons`에만 더함. 보호자에게 다시 묻지 않음 |
| `consulting` | 복지사가 다시 물음, 답, 마감 | `consulting` 그대로 | 요청과 결과만 기록 |
| `candidate`, `checking` | 긴급 도움 요청(`sos`, P16이 부름) | `escalated` | 이유는 `sos`. 기다리던 요청은 그대로 두고, 마감돼도 이유를 덮어쓰지 않는다 |
| 아무 상태 | 점수가 80 이상 | 바뀌지 않음 | **점수로는 보호자를 건너뛰지 않는다** |

- 위험 신호는 `posture`, `edge_alert`(무동작), `sudden_drop` 세 가지다.
- "보호자에게 물을 수 있음"은 `guardians`에 한 명 이상 있고 `guardian_alert` 동의가 있다는 뜻이다. 여러 명이면 `priority`가 가장 작은 한 명에게 보낸다.
- `escalated`가 될 때 `escalated_at`과 `escalate_reason`을 적는다. 이미 적혀 있으면 덮어쓰지 않는다.

## 5. 구현 조건

### 5-1. `ensure_case(conn, elder_id, trigger, score_id=None, event_key=None, text=None)`

다른 모듈이 1초나 1분마다 부른다. 케이스 id 또는 `None`을 돌려준다.

1. `pg_advisory_xact_lock`으로 대상자마다 한 번에 하나만 들어오게 한다.
2. `gait` 동의가 없으면 아무것도 하지 않고 `None`.
3. `event_key`가 이 대상자의 **닫힌 케이스를 포함한** 어떤 케이스의 `reasons`에 이미 있으면 그 케이스 id만 돌려주고 끝낸다. 같은 급락이 이어지는 동안 매분 불려도 한 번만 묻는 이유가 이것이다.
4. 열린 케이스가 있으면 `reasons`에 `{trigger, at, key, text}`를 더한다. `trigger` 컬럼은 처음 값을 유지한다. 기다리는 요청이 있으면 새로 보내지 않고 **마감도 늘리지 않는다.**
5. 없으면 위 표대로 만든다.
6. 케이스와 요청을 같은 트랜잭션에서 만든다. 하나만 남는 일이 없어야 한다.

### 5-2. 안부 요청

- 마감은 `CHECKIN_DEADLINE_S`(기본 30)초다. `deadline_at = now() + 간격`을 **DB 시각**으로 계산한다.
- `POST /cases/{id}/checkins` (`worker`) `{target, deadline_s?}`: `target`은 `guardian` 또는 `elder`. `deadline_s`는 10~86400. 기다리는 요청이 있거나 종결한 케이스면 409. 물을 사람이 없으면 409와 이유. `requested_by`는 `worker`, 서버가 만든 것은 `server`.
- 응답: `{id, status: "sent", deadline_at}`

### 5-3. `GET /checkins` (`guardian`, `elder`)

- `items`: 나에게 온, 아직 답하지 않았고 마감 전인 요청. 먼저 마감되는 순서.
- `last`: 나에게 온 요청 중 가장 최근에 끝난 하나. 12시간이 지났으면 `null`. `can_answer_late`는 `result`가 `no_answer`이고, 늦은 답이 없고, 케이스가 열려 있을 때만 참이다. `cancelled`는 `last`에 넣지 않는다.
- `message`는 이유에 따라 다르다.

| 이유 | 보호자 문구 | 어르신 문구 |
| --- | --- | --- |
| `posture`, `edge_alert` | 평소와 다른 움직임이 있었습니다. 지금 안부를 확인해 주세요. | 잠시 여쭤볼게요. 괜찮으세요? |
| 나머지 | 최근 보행 활동량이 줄었습니다. 안부를 확인해 주세요. | 걸음이 조금 줄어서 여쭤봐요. |

- 점수, 걸음 수, 위치, `reasons[].text`는 보호자와 어르신 응답에 넣지 않는다.

### 5-4. `POST /checkins/{id}/answer`

- 내 요청이 아니면 403, 없으면 404. `result`는 `ok`, `needs_help`, `no_contact`. 어르신은 `no_contact`를 고를 수 없다. `note`는 200자까지이고 앞뒤 빈칸을 자른다. 빈 글은 `null`.
- 요청 줄을 `SELECT ... FOR UPDATE`로 잡고 **DB 시각으로** 마감을 다시 확인한다. 주기 작업이 아직 돌지 않았더라도 마감이 지났으면 먼저 `no_answer`로 닫고 케이스를 넘긴 뒤 늦은 답으로 처리한다.
- 마감 전: 결과를 저장하고 `{id, status: "answered", result}`
- 마감 뒤: `late_result`, `late_note`, `late_at`에 저장하고 `{id, status: "late", result}`. `result`와 케이스 상태는 그대로다. 복지사에게 `checkin_late` 알림을 보낸다.
- 이미 답했거나, 취소됐거나, 늦은 답을 보낸 적이 있거나, 케이스가 종결됐으면 409.

### 5-5. 마감 확인 (`jobs.py`, 2초마다)

- 마감이 지난 요청을 `FOR UPDATE SKIP LOCKED`로 잡아 한 건씩 처리한다. 한 건에서 오류가 나도 나머지를 계속한다.
- 서버가 꺼져 있던 동안 마감된 것도 켜지면 바로 처리된다.
- 답과 마감 처리가 동시에 일어나도 결과는 하나여야 한다.

### 5-6. 조회와 수정

- `GET /cases` (`worker`): 명세의 항목. 자기 담당만. `?status=` 거르기. `GET /cases/{id}`는 `check_elder()`를 거치고 `score_detail`, `virtual_history`, `checkins`(`late_*`, `requested_by` 포함, 오래된 순), `consults`(상담마다 `services`: `service_links`에서 `consult_id`가 같은 줄의 `source`, `service_id`, `place_id`, `name`), `service_links`, `last_run`을 붙인다. 뒤의 세 가지는 해당 테이블에서 읽기만 한다. `last_run`은 가장 최근 `agent_runs` 한 줄을 `/agent/ask` 응답 모양(`run_id`는 `id`)으로 바꾼 것이고, `llm`이 `ok`가 아니면 `note`에 "설명 없이 규칙으로 고른 결과입니다"를 넣는다. 2초마다 불리므로 접근 기록은 1분에 한 번만 남긴다.
- `PATCH /cases/{id}`: `{facts}`, `{need_type}`만 받아 `agent.service.reclassify(conn, case_id, facts, need_type)`로 넘긴다. **요청에 없는 쪽은 `cases`에 저장된 지금 값을 넘긴다.** 빠진 것을 `None`으로 넘기면 질문에 답할 때마다 복지사가 고른 방향이 풀린다. `{need_type: null}`을 직접 보냈을 때만 `None`을 넘긴다. `facts`도 온 항목만 바꾸고 나머지는 지금 값을 쓴다. `{status: "closed"}`는 400과 함께 "아직 지원하지 않습니다"로 답한다. 다음 작업에서 채운다. 다른 필드도 400이다.
- `cancel_pending_checkins(conn, elder_id)`: 보호자에게 보낸 기다리는 요청을 `cancelled`로 닫고 표대로 넘긴다. 닫은 개수를 돌려준다.

### 5-7. 알림

상태가 바뀌는 곳에서 `notifications.service.notify(conn, user_id, kind, title, body, case_id)`를 부른다. 문구는 A4 표를 그대로 쓰고, `kind`는 명세의 다섯 가지 중 하나다. 이 함수는 지금 빈 함수이므로 시험에서는 가짜로 바꿔 확인한다. 알림이 실패해도 상태 전환은 되돌리지 않는다.

**실제 보호자나 기관에 전화, 문자, 이메일을 보내는 코드를 넣지 않는다.**

## 6. 시험 (`tests/test_cases.py`)

시간은 `deadline_at`을 DB에서 과거로 바꿔 흉내 낸다. 시험에서 30초를 기다리지 않는다.

1. `posture` 한 번 → `checking`, 요청 1개, 보호자 알림 1번. 마감은 30초 뒤
2. 같은 `event_key`로 10번 → 요청은 여전히 1개. 다른 `event_key`로 한 번 더 → 이유 2개, 요청 1개, 마감 그대로
3. 스레드 10개가 동시에 부름 → 열린 케이스 1개, 요청 1개
4. 점수 95인 대상자도 보호자에게 먼저 감
5. 보호자 없음 → `escalated`, `no_guardian`. 동의 없음 → `no_consent`. 요청은 만들지 않음
6. `gradual_decline` → `candidate`, 요청 없음. 이어서 `sudden_drop` → 같은 케이스가 `checking`이 되고 요청 1개
7. `ok` → `checking` 그대로, 그 뒤 주기 작업을 돌려도 넘어가지 않음
8. `needs_help` → 마감 전이어도 바로 `escalated`
9. 마감 지남 + 주기 작업 → `no_answer`, `escalated`
10. 마감은 지났지만 주기 작업이 돌기 전에 온 답 → `late`로 저장되고 케이스는 `escalated`
11. 늦은 답 두 번째 → 409
12. 답과 마감 처리를 동시에 실행해 20번 반복 → 항상 결과가 하나이고 상태와 어긋나지 않음
13. 케이스를 닫은 뒤 같은 급락의 `event_key` → 새 케이스가 생기지 않음. 새 급락 → 생김
14. `consulting`에서 다시 묻고 답이 없어도 상태가 그대로
15. `guardian1`이 1번 대상자의 요청을 조회·응답할 수 없음
16. 보호자 응답 JSON 전체에 `score`, `steps`, `lat`, `reasons`라는 키가 없음

실행: `cd server && python -m pytest -q`

## 7. 하지 말 것

- 상담 저장, 연계, 종결, 알림 저장과 푸시, 화면을 만들지 않는다.
- 새 패키지를 넣지 않는다. 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.
- 시험이 실패하면 기대값이 아니라 구현을 고친다.

## 8. 끝나면 보고할 것

시험의 실제 출력, 바꾼 파일, 위 표와 다르게 한 전환과 이유, 확인하지 못한 것.
