# 28조 API 명세 · DB 스키마

Dec 17, 2026 · @김신영

## 개요와 공통 규칙

모든 화면과 슬리퍼는 FastAPI 서버 하나의 `/api/v1` 아래 REST API로만 통신하고, 서버가 PostgreSQL에 기록과 계산 결과를 저장한다. 4명이 당일 동시에 작업할 수 있도록 요청·응답 형식을 이 문서로 먼저 고정하고, 바꿀 때는 이 문서부터 고친다.

| 항목 | 규칙 |
| --- | --- |
| 기본 주소 | `https://<서비스명>.onrender.com/api/v1` (서비스명 미정). 웹·PWA는 같은 주소에서 제공 |
| 데이터 형식 | JSON, UTF-8. 필드 이름은 `snake_case` |
| 시각 | API 응답은 ISO 8601 한국 시간(`2026-12-19T03:12:00+09:00`). 슬리퍼 원시 자료만 epoch 밀리초. 하루 경계는 한국 시간 0시 |
| 사람 인증 | `POST /auth/login`으로 받은 토큰을 `Authorization: Bearer <token>`에 넣는다. 역할은 `worker`(복지사), `guardian`(보호자), `elder`(어르신), `admin`(시연 관리) 4종이고 시연용 계정만 쓴다 |
| 슬리퍼 인증 | 헤더 `X-Device-Key`에 기기별 키. 키는 펌웨어 설정 파일과 서버 환경변수에만 두고 git에 올리지 않는다 |
| 출처 표시 | 보행 값에는 모두 `source`를 붙인다: `slipper`(실측), `replay`(공개 데이터 재생), `virtual`(시연용 가상 일별 기록) |
| 빈 값 | 측정하지 못한 값은 0이 아니라 `null`로 두고 이유를 함께 보낸다. 예: `{"steps": null, "missing_reason": "no_data"}` |
| 목록 응답 | `{"items": [...], "next_cursor": null}` 형식. 기본 50개 |

### 오류 형식

모든 오류는 같은 모양으로 돌려준다.

```json
{"error": {"code": "VALIDATION", "message": "hz는 50이어야 합니다", "detail": {"field": "hz"}}}
```

| HTTP | code | 쓰는 경우 |
| --- | --- | --- |
| 400 | `VALIDATION` | 필드 누락, 형식 오류 |
| 401 | `UNAUTHORIZED` | 토큰·기기 키 없음 또는 틀림 |
| 403 | `FORBIDDEN` | 역할 권한 밖의 요청(예: 보호자가 다른 어르신 조회) |
| 404 | `NOT_FOUND` | 없는 대상자·케이스 |
| 409 | `CONFLICT` | 이미 답했거나 취소된 안부 요청에 다시 응답, 종결한 케이스 수정 |
| 503 | `UPSTREAM` | 공공데이터 API 실패. 저장해 둔 응답으로 대신했으면 오류 대신 `"cache": "sample"`을 붙여 200 |

## 보행 입력 API

보행 기록은 슬리퍼 실측과 공개 데이터 재생 두 경로로 들어오며, 서버는 둘을 같은 분 단위 통계로 바꿔 `source`만 다르게 저장한다. 슬리퍼는 1초마다 묶음 하나를 보내고, 서버는 `(device_id, boot, seq)`가 같은 묶음을 한 번만 저장한다.

| 메서드 | 경로 | 보내는 쪽 | 설명 |
| --- | --- | --- | --- |
| POST | `/ingest/batch` | 슬리퍼 | 1초 묶음(원시 50행 + 엣지 이벤트) 수신 |
| POST | `/replay/start` | admin | 공개 인솔 기록을 지정한 대상자의 입력으로 재생 시작 |
| POST | `/replay/stop` | admin | 재생 중지 |

### POST /ingest/batch

슬리퍼 한 짝이 1초마다 보낸다. 좌우는 따로 보내고 서버가 `elder_id`로 묶는다.

```json
{
  "device_id": "SL01-L",
  "side": "L",
  "fw": "0.1.0",
  "boot": 2847153921,
  "hz": 50,
  "seq": 1834,
  "t0_ms": 1797609600000,
  "clock": "ntp",
  "rssi": -61,
  "samples": [[0, 78, -21, 4052, 6, -20, 4, 1830, 240], [20, 76, -22, 4047, 8, -19, 5, 1902, 260]],
  "events": [
    {"type": "heel_strike", "t": 120},
    {"type": "ball_load", "t": 260},
    {"type": "toe_off", "t": 640}
  ],
  "minute": {"start_ms": 1797609540000, "steps": 34, "still_s": 12, "worn": true},
  "alert": null
}
```

| 필드 | 형식 | 설명 |
| --- | --- | --- |
| `device_id` | 문자열 | 기기 이름. `SL01-L`, `SL01-R` |
| `side` | `L` / `R` | 왼발·오른발 |
| `fw` | 문자열 | 펌웨어 버전 |
| `hz` | 정수 | 샘플링 주기, 50 고정 |
| `seq` | 정수 | 부팅 후 1부터 증가. 재부팅하면 다시 1부터 시작하므로, 부팅마다 새로 뽑는 난수 `boot`(esp\_random)와 함께 중복을 판별한다 |
| `t0_ms` | 정수 | 첫 샘플의 epoch 밀리초 |
| `clock` | `ntp` / `uptime` | NTP 동기화 실패 시 `uptime`(부팅 후 경과 ms)으로 보내고 서버가 수신 시각으로 맞춘다 |
| `samples` | 배열 | 행마다 `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]`. `t`는 `t0_ms` 기준 ms, 가속도·각속도는 MPU-6050 원시값(정수)이며 범위는 ±8g(4096 LSB/g), ±500°/s(65.5 LSB)다. 센서를 읽지 못한 행은 이 여섯 값이 `null`이다. 0으로 채우지 않는다. FSR은 ADC 0\~4095 |
| `events` | 배열 | 보드가 검출한 이벤트. `heel_strike`(뒤꿈치 딛음), `ball_load`(발볼로 하중 이동), `toe_off`(발 떼기). `t`는 `t0_ms` 기준 ms |
| `minute` | 객체 또는 null | 1분이 끝난 묶음에만 붙인다. 그 1분의 걸음 수, 정지 초, 착용 여부 |
| `alert` | 객체 또는 null | 1차 이상 신호. 착용 중 움직임 없음이 기준 시간을 넘으면 `{"type": "no_motion", "still_s": 1800}` |

응답은 다음과 같다. 시각은 NTP로 맞추고, 슬리퍼는 `server_ms`로 시계 차이를 확인한다.

```json
{"stored": true, "seq": 1834, "duplicate": false, "server_ms": 1797609601042}
```

- 전송에 실패하면 최근 30개 묶음을 보드 메모리에 보관했다가 순서대로 다시 보낸다.
- 이미 받은 `seq`는 `"duplicate": true`와 함께 200을 돌려줘, 보드가 같은 묶음을 계속 다시 보내지 않게 한다.
- 동의가 철회된 대상자의 기기는 저장하지 않고 `{"stored": false, "reason": "consent_withdrawn"}`으로 200을 돌려준다. 오류가 아니므로 보드는 다시 보내지 않는다.
- 체중이 실려 FSR이 4095 근처에 계속 머물면 서버는 그 날의 하중 비율을 `null`로 두고 접지 시간만 쓴다.

### POST /replay/start

공개 인솔 기록을 시간순으로 읽어 `/ingest/batch`와 같은 처리 과정에 `source: "replay"`로 넣는다. 발바닥 압력 히트맵도 이 재생 자료로 그린다.

```json
{"elder_id": 1, "dataset": "zenodo_19662017", "subject": "S03", "speed": 10}
```

- `speed`는 재생 배속이다. 2주 변화를 시연 시간 안에 보여 줄 때 쓴다.
- 생활 변화(2주 감소)는 PMData의 분 단위 걸음 수를 `daily_metrics`에 미리 넣어 두는 방식으로 보여 준다. 서로 다른 사람의 기록은 한 대상자에 섞지 않는다.

## 웹·PWA API

복지사 웹은 대상자 목록 → 개인 상세 → 케이스 처리 순서로, 어르신·보호자 PWA는 오늘 상태와 안부 요청만 다룬다. 보호자와 어르신은 자기와 연결된 대상자만 조회할 수 있고, 복지사가 대상자 상세를 열 때마다 서버가 접근 이력을 남긴다.

### 경로 목록

| 메서드 | 경로 | 역할 | 설명 |
| --- | --- | --- | --- |
| POST | `/auth/login` | 전체 | `{username, password}` → `{token, role, user_id, elder_id}` |
| GET | `/me` | 전체 | 내 계정과 연결된 대상자 |
| GET | `/elders` | worker | 대상자 목록. `?sort=care_score&region=11140` |
| GET | `/elders/{id}` | worker, admin | 대상자 정보, 동의 상태, 기기, 보호자 |
| GET | `/elders/{id}/metrics/daily` | worker | 일별 지표. `?from=2026-11-20&to=2026-12-18` |
| GET | `/elders/{id}/metrics/hourly` | worker | 시간대별 활동. `?date=2026-12-18` |
| GET | `/elders/{id}/live` | worker | 최근 10초 좌우 FSR 값(실시간 그래프, 1초 폴링) |
| GET | `/elders/{id}/heatmap` | worker | 공개 인솔 재생 프레임(발바닥 압력 히트맵) |
| GET | `/elders/{id}/score` | worker | 최신 돌봄 필요도와 항목별 근거 |
| PUT | `/elders/{id}/consent` | elder, admin | 동의 변경. 철회 시 수집·알림 즉시 중단 |
| GET | `/map/risk` | worker | 동별 대상자 수와 위험 단계 집계 |
| GET | `/cases` | worker | 케이스 목록. `?status=candidate` |
| GET | `/cases/{id}` | worker | 케이스 상세(점수, 안부 결과, 상담, 연계) |
| PATCH | `/cases/{id}` | worker | 상태·담당자 변경, 종결 사유 |
| POST | `/cases/{id}/checkins` | worker, 서버 | 보호자 안부 요청 생성 + 알림 발송 |
| GET | `/checkins` | guardian, elder | 나에게 온 미응답 안부 요청 |
| POST | `/checkins/{id}/answer` | guardian, elder | 안부 응답 |
| GET | `/cases/{id}/consults` | worker | 상담 기록 목록 |
| POST | `/cases/{id}/consults` | worker | 상담 기록과 연계 서비스 저장 |
| GET | `/me/elders` | guardian | 연결된 어르신의 최근 활동 한 줄. 걸음 수와 점수는 주지 않음 |
| GET | `/me/today` | elder | 오늘 걸음, 슬리퍼 좌우 연결 상태, 미응답 안부 |
| GET | `/notifications` | 전체 | 앱 안 알림 목록 |
| POST | `/notifications/read` | 전체 | `{ids: [...]}` 읽음 처리 |
| GET | `/push/vapid-public-key` | 전체 | Web Push 공개키 |
| POST | `/push/subscribe` | 전체 | 브라우저 구독 정보 저장 |
| POST | `/demo/scenario/{name}` | admin | 시연 자료 초기화와 시나리오 적재. 이름은 `main` 하나 |

### GET /elders 응답

```json
{
  "items": [
    {
      "id": 1,
      "alias": "어르신 A",
      "age": 78,
      "dong": "신당동",
      "care_score": 82,
      "level": "high",
      "trend": "sudden_drop",
      "open_case_id": 12,
      "collection": {"status": "ok", "last_received_at": "2026-12-19T03:12:41+09:00"}
    }
  ],
  "next_cursor": null
}
```

- `level`: `low`, `watch`, `high`. 구간 경계는 미결정 사항 참고.
- `trend`: `sudden_drop`(급락), `gradual_decline`(점진 하락), `stable`, `forming`(기준선 형성 중).
- `collection.status`: `ok`, `stale`(10분 이상 수신 없음), `virtual`(시연용 가상 기록만 있는 대상자. 수신이 끊긴 것으로 보지 않는다), `none`(기기와 기록 없음). 수신이 끊긴 대상자는 점수보다 이 상태를 먼저 보여 준다.

### GET /elders/{id}/metrics/daily 응답

```json
{
  "items": [
    {
      "date": "2026-12-18",
      "source": "slipper",
      "valid": true,
      "steps": 1840,
      "active_min": 52,
      "still_max_min": 210,
      "night_still_min": 380,
      "stance_diff_pct": 7.4,
      "stride_diff_pct": 3.1,
      "stride_cv_pct": 4.8,
      "heel_to_ball_ms": 142,
      "load_ratio_lr": null,
      "stride_length": null,
      "missing_reason": {"load_ratio_lr": "saturated", "stride_length": "unverified"}
    }
  ]
}
```

측정이 부족한 날은 `valid: false`, 지표는 `null`, `missing_reason: {"all": "no_data"}`로 돌려준다. 그래프는 이 날을 0이 아니라 빈칸으로 그린다.

### GET /elders/{id}/score 응답

```json
{
  "score": 82,
  "level": "high",
  "computed_at": "2026-12-19T03:00:00+09:00",
  "weights_version": "demo-1",
  "components": [
    {"key": "activity", "weight": 40, "points": 36, "evidence": "최근 14일 걸음 수가 기준선 대비 60% 감소"},
    {"key": "stability", "weight": 20, "points": 11, "evidence": "좌우 접지 시간 차이가 기준선보다 커짐"},
    {"key": "welfare_gap", "weight": 30, "points": 27, "evidence": "이용 중인 급식 지원 외 이동 지원 서비스 없음(시연용 가상 이력)"},
    {"key": "environment", "weight": 10, "points": 8, "evidence": "한파주의보 발효 중"}
  ],
  "missing": ["stride_length"]
}
```

위 숫자는 형식을 보여 주는 예시다. 실제 계산식은 분석 명세에서 정한다.

### 안부 요청과 응답

```json
POST /cases/12/checkins
{"target": "guardian", "deadline_s": 30}
→ {"id": 30, "status": "sent", "deadline_at": "2026-12-19T03:14:30+09:00"}

POST /checkins/30/answer
{"result": "needs_help", "note": "요즘 다리가 아파 외출을 못 하신다고 함"}
→ {"id": 30, "status": "answered", "result": "needs_help"}
```

- `result`: `ok`(괜찮음), `needs_help`(도움 필요), `no_contact`(연락 안 됨).
- 알림 문구에는 "최근 보행 활동량 감소" 같은 상태 요약만 넣고 위치·의료 정보는 넣지 않는다.
- **서버가 자동으로 만드는 요청**: `posture`, `no_motion`, `sudden_drop`이 생기면 복지사가 누르지 않아도 보호자에게 보낸다. 같은 하락에는 한 번만 보낸다. `gradual_decline`과 `threshold`는 복지사가 버튼으로 보낸다. 기준은 [`gait-signals.md`](gait-signals.md) 4장이다.
- 서버는 2초마다 마감이 지난 요청을 찾아 `no_answer`로 닫고 케이스를 복지사에게 넘긴다(`escalated`). 답을 받을 때도 같은 마감을 확인한다.
- **점수가 높아도 보호자를 건너뛰지 않는다.** 보호자가 없거나 `guardian_alert` 동의가 없을 때만 바로 복지사에게 넘긴다.
- 마감 뒤에 온 답은 `200 {"status": "late"}`로 받아 `late_result`, `late_note`, `late_at`에 따로 저장한다. `result: "no_answer"`와 케이스 상태는 바꾸지 않는다. 이미 답했거나, 취소됐거나, 늦은 답을 한 번 보냈거나, 케이스가 종결됐으면 409다.

### 상담 기록 저장

```json
POST /cases/12/consults
{
  "summary": "무릎 통증으로 외출 감소. 식사는 거르는 날이 있음",
  "decision": "link",
  "services": [
    {"source": "central", "service_id": "WLF00000000", "name": "노인맞춤돌봄서비스", "status": "proposed"},
    {"source": "meal", "place_id": 201, "name": "인근 무료급식소", "status": "proposed"}
  ],
  "next_action": "신청 서류 안내 전화",
  "next_date": "2026-12-22"
}
```

`decision`: `link`(연계), `monitor`(관찰 유지), `false_alarm`(오탐), `no_need`(필요 없음). `false_alarm`과 연계 결과는 이후 재학습 자료로 쓰기 위해 그대로 남긴다.

### 화면이 쓰는 나머지 응답 형식 (12-18 추가)

웹 UI(`web/`)를 만들면서 예시가 없던 응답의 형식을 정했다. 타입 전체는 `web/src/api/types.ts`에 있고, 바꿀 때는 두 곳을 같이 고친다.

| 경로 | 응답 |
| --- | --- |
| `GET /elders/{id}` | `/elders` 항목 + `consent: {gait, guardian_alert}`, `guardian: {relation} \| null`, `virtual_history: [{name, status}]` (`status`: `using`, `ended`, `unknown`) |
| `GET /elders/{id}/metrics/daily` | `items` 외에 `baseline: {steps, status}`(`forming`, `ready`), `change_date`(변화 판정일, 없으면 `null`) 추가 |
| `GET /elders/{id}/metrics/hourly` | `{items: [{hour, steps}]}` 24개, 기록이 없으면 `steps: null` |
| `GET /elders/{id}/live` | `{hz, window_s, received_at, L: {heel: [], ball: []} \| null, R: 같은 형식, deviation}`. `deviation`은 `{status, window_s, features: [{key, label, unit, value, usual, z, out}], profile_version, reason}` 또는 학습 전이면 `null`. `status`: `normal`, `changed`, `unknown` |
| `GET /elders/{id}/heatmap` | `{dataset, subject, hz, points: [{x, y}], frames: [{L: [], R: []}]}`. `points`는 왼발 기준 0\~1 좌표(안쪽이 x=1, 발끝이 y=0), 프레임 값은 0\~1 |
| `GET /map/risk` | `{items: [{dong, total, high, watch, low, unscored}]}`. 수신이 끊겼거나 점수가 없는 사람은 `unscored`로만 센다 |
| `GET /cases` | 항목: `{id, elder_id, alias, age, dong, status, trigger, reasons, score, level, opened_at, skipped_guardian, escalated_at, escalate_reason, closed_at, outcome}`. `closed_at`과 `outcome`(`linked`, `stable`, `declined`)은 없으면 `null`이고, 오탐이나 필요 없음으로 닫힌 케이스는 `outcome`만 `null`이다. `skipped_guardian`은 보호자가 없거나 동의가 없을 때만 참. `reasons`는 `[{trigger, at, key, text}]`. `key`는 같은 사건을 두 번 묻지 않기 위한 값이고 `text`는 화면에 보여 줄 한 줄 이유 |
| `GET /cases/{id}` | 위 항목 + `score_detail`(`/score` 형식), `virtual_history`, `checkins`(`requested_by`, `late_result`, `late_note`, `late_at` 포함, 오래된 순), `consults`(`[{id, held_at, summary, decision, next_action, next_date, services: [{source, service_id, place_id, name}]}]`, 오래된 순), `last_run`(`/agent/ask` 응답 또는 `null`) |
| `GET /checkins` | `{items: [{id, case_id, target, alias, message, reason, sent_at, deadline_at, answered_at, result, note}], last}`. `reason`은 케이스의 `trigger`. `last`는 가장 최근에 끝난 요청 `{id, alias, result, deadline_at, escalated_at, escalate_reason, can_answer_late}` 또는 `null`. 이관 결과를 보호자 화면에 보여 줄 때 쓴다 |
| `GET /me/elders` | `{items: [{id, alias, activity, source, last_recorded_at}]}`. `activity`: `usual`, `less`, `forming`, `unknown` |
| `GET /me/today` | `{alias, steps, source, missing_reason, slipper: {L, R, last_received_at}, pending_checkin}` |
| `POST /agent/ask` | 추천 항목에 `usage`(`using`, `needs_check`) 추가. 기존 이용 여부를 화면에 표시하는 데 쓴다 |

- `/me/elders`의 `activity`는 서버가 정한다. 수신 상태가 `ok`나 `virtual`이 아니면 `unknown`, 변화 판정이 `forming`이면 `forming`, `stable`이면 `usual`, `sudden_drop`·`gradual_decline`이면 `less`다. `unknown`이면 `source`는 `null`이다. 보호자 알림 동의(`guardian_alert`)를 철회한 어르신은 목록에서 뺀다.
- 안부 응답이 `needs_help`나 `no_contact`면 케이스를 `escalated`로 넘긴다. `ok`면 `checking`에 두고 복지사가 상담 기록으로 마무리한다.
- 이미 `consulting`인 케이스에서 안부를 다시 물어도 상태는 바뀌지 않는다.
- 상담 결과가 `false_alarm`이나 `no_need`면 `closed`, 나머지는 `consulting`으로 바꾼다.

### 기능 명세에 맞춰 추가한 API (안, 12-18)

[`features/`](features/README.md)의 기능에 필요해 추가했다. 웹 코드에는 아직 반영하지 않았다.

| 메서드 | 경로 | 역할 | 내용 | 기능 |
| --- | --- | --- | --- | --- |
| PATCH | `/service-links/{id}` | worker | `{status}` → 바뀐 연계 항목. 종결한 케이스면 409 | F3 |
| GET | `/replay/status` | admin | `{running, elder_id, dataset, subject, speed, progress}`. `progress`는 0\~1 | J3 |
| PUT | `/elders/{id}/gait-profile` | admin | 개인 걸음 학습 결과 저장. `{version, window_s, sides, stand: {L, R}, features: {이름: {median, mad, floor}}, n_windows, recorded_at}` | C5 |
| GET | `/elders/{id}/gait-profile` | worker, admin | `?window_s=10` 저장한 학습 결과. 없으면 404 | C5 |
| POST | `/demo/timeline/start` | admin | `{elder_id, seconds_per_day: 5}`. 가상 일별 기록을 하루씩 공개하고 그때마다 판정한다. 가상 대상자가 아니면 400 | J5 |
| GET | `/demo/timeline` | admin, worker | `{running, elder_id, virtual_date, day, total_days, seconds_per_day}` | J5 |
| DELETE | `/push/subscribe` | 전체 | `{endpoint}` 구독 해제. 로그아웃할 때 부른다 | A2 |

이미 있는 경로의 형식은 다음과 같이 정하거나 넓힌다.

| 경로 | 내용 | 기능 |
| --- | --- | --- |
| `GET /notifications` | `{items: [{id, kind, title, body, case_id, created_at, read_at}], unread}`. `kind`: `checkin_request`, `checkin_answer`, `checkin_no_answer`, `checkin_late`, `case_escalated` | A4 |
| `POST /push/subscribe` | `{endpoint, keys: {p256dh, auth}}` (브라우저가 준 구독 정보 그대로) | A5 |
| `GET /elders` | `admin`도 조회 가능. `collection.status`에 `withdrawn`(보행 측정 동의 철회) 추가 | B2, J2 |
| `GET /weather/alerts` | `{items: [{kind, level, starts_at, ends_at}], cache, fetched_at}`. `level` 예: `한파주의보` | B4 |
| `GET /elders/{id}/metrics/daily` | `baseline.metrics: {stance_diff_pct, stride_diff_pct, stride_cv_pct, heel_to_ball_ms}` 추가 | C3 |
| `GET /elders/{id}/metrics/daily` 항목 | `gait_changed`(`true`, `false`, 모르면 `null`), `gait_out`, `gait_valid` 추가. 그날 본인 평소에서 벗어난 묶음 수와 계산할 수 있었던 묶음 수. 예전 `gait_score`는 쓰지 않는다 | E1 |
| `PATCH /cases/{id}` | `{facts: {ltc_grade, lives_alone, low_income}}`(`yes`, `no`, `unknown`)와 `{need_type}`(`null`이면 측정 결과로 되돌림)을 저장하고 `last_run`의 후보를 규칙으로 다시 나눈다. LLM은 부르지 않는다 | E1 |
| `POST /agent/ask`, `last_run` | 아래 '분류와 후보 형식' | E1, E2 |
| `PATCH /cases/{id}` | 종결은 `{status: "closed", outcome}`. `outcome`: `linked`, `stable`, `declined` | D4 |
| `GET /cases` | `next_date`, `next_action` 추가. 가장 최근 상담 기준 | F4 |
| `GET /cases/{id}` | `service_links: [{id, source, service_id, place_id, name, status, updated_at}]` 추가 | F3 |
| `GET /map/risk` | 동 중심 좌표 `lat`, `lng` 추가. 없으면 `null` | G2 |
| `PUT /elders/{id}/consent` | `{scope, granted}` → `{gait, guardian_alert}` | J2 |
| `POST /replay/stop` | `{elder_id}`. 재생 중이 아니어도 200 | J3 |

- 보호자 알림 동의를 철회하면 기다리던 안부 요청의 `checkins.result`를 `cancelled`로 닫고 케이스를 `escalated`로 넘긴다.

### 계획서 비교 뒤 추가한 API (12-19 확정)

| 메서드 | 경로 | 역할 | 내용 | 기능 |
| --- | --- | --- | --- | --- |
| POST | `/me/reports` | elder | `{kind}` → `201 {id, kind, created_at, case_id}`. `case_id`는 `sos`가 아니면 `null` | I6, I7 |
| GET | `/me/services` | guardian | `{items: [{link_id, elder_id, alias, name, summary, status, requested_at, updated_at, source, link}]}`. 담당 복지사가 상담에서 제안한 지원(`service_links`)만. 종결한 케이스의 것도 최근 케이스면 보인다 | H7 |
| POST | `/me/services/{link_id}/request` | guardian | 본문 없음 → 바뀐 항목. `status`가 `proposed`이고 아직 요청하지 않았을 때만. 아니면 409 | H7 |

- `kind`: `ok`(괜찮아요), `sick`(몸이 아파요), `no_meal`(밥 못 먹었어요), `no_sleep`(잠 못 잤어요), `lonely`(적적해요), `hospital`(병원 가야 해요), `sos`(긴급 도움 요청).
- `last_report: {kind, created_at} | null`을 더한다: `GET /me/today`, `GET /me/elders` 항목, `GET /elders` 항목, `GET /elders/{id}`. 오늘(KST) 것만 준다. `sos`는 확인하지 않은 채 날이 바뀌어도 사라지면 안 되므로 날짜와 상관없이 가장 최근 것을 준다.
- `sos`가 아닌 보고는 기록하고 보여 주기만 한다. 케이스를 만들거나 점수를 바꾸지 않는다.
- `sos`는 열린 케이스가 없으면 만들고(`trigger: "sos"`), 있으면 `reasons`에 "긴급 도움 요청을 눌렀음"을 더한다. 케이스가 `consulting`이 아니면 바로 `escalated`, `escalate_reason: "sos"`로 바꾼다. 60초 안에 다시 누르면 새로 만들지 않고 앞의 것을 돌려준다. 안부 요청을 만들지 않으므로 30초를 기다리지 않는다.
- `GET /me/elders` 항목에 `sos: {created_at, seen} | null`을 더한다. 그 `sos`가 들어간 케이스가 `consulting`이나 `closed`가 되면 `seen`은 참이다(복지사가 확인함).
- `GET /cases/{id}`의 `service_links` 항목에 `requested_at`(보호자가 신청을 요청한 시각, 없으면 `null`)을 더한다. 복지사가 상태를 바꿔도 남는다.
- 시연 환경에서는 화면 안의 알림만 바뀐다. 실제 보호자, 기관, 119에 연락하지 않는다.
- 추천 결과(`POST /agent/ask`, `last_run`)에 `empty_sources: [{name, text, fetched_at}]`를 더한다. 찾았지만 결과가 없는 자료를 밝힌다. 예: `{"name": "민간 자원", "text": "중구 어르신 대상 0건(자원정보서비스)"}`.
- `GET /elders`와 `GET /elders/{id}`에도 같은 `sos`를 더한다. `seen: false`인 사람이 목록 맨 앞이다.
- `GET /places/nearby`는 `?elder_id=`도 받는다(worker). 좌표를 화면에 보내지 않고 서버가 그 사람이 사는 동의 중심에서 잰다. `distance_m`이 작은 것부터, 없는 것은 뒤에 준다.
- 시설 후보에 `source: "meal"`(무료급식소)이 들어갈 수 있다. `extra: {target, days, time, address}`. `distance_m`은 어르신이 사는 동의 중심에서 잰 직선거리다. 좌표가 없으면 `null`이고 목록에서는 뒤에 둔다.

#### 분류와 후보 형식

규칙과 근거는 [`service-matching.md`](service-matching.md)에 있다. `/agent/ask` 응답에 다음을 더한다.

```json
{
  "classification": {
    "type": "mobility", "measured": "mobility", "label": "걸음이 줄고 걸음새도 평소와 달라졌습니다", "direction": "집으로 찾아가는 지원",
    "safety": true, "agrees": true, "rules_version": "demo-1",
    "blocked": null,
    "signals": [{"key": "steps", "label": "하루 걸음 수", "unit": "걸음", "before": 4200, "after": 1630, "worse": true, "period_label": "최근 2일"}],
    "questions": ["요즘 식사와 장보기는 어떻게 하고 계세요?"]
  },
  "facts": {"ltc_grade": "unknown", "lives_alone": "yes", "low_income": "yes"},
  "llm": "ok", "note": null
}
```

- `type`은 복지사가 바꿀 수 있고 `measured`는 측정 결과 그대로다. 값은 `mobility`, `outing`, `unstable`, `steady`.
- 걸음새를 알 수 없으면 `measured`는 `null`이고, 복지사가 방향을 고르기 전에는 `type`과 `direction`도 `null`, `recommendations`는 `[]`다.
- `blocked`: 분류하지 않은 이유. `few_days`(유효일 5일 미만), `no_signal`(수신이 끊겼거나 기록이 없음), 분류했으면 `null`. 값이 있으면 방향을 골라도 후보를 만들지 않는다.
- `signals[].period_label`은 실제로 비교한 기간이다(`최근 2일`, `최근 7일`).
- `llm`: `ok`, `skipped`(부르지 않음), `timeout`, `invalid`. `ok`가 아니면 `answer`는 `null`이고 `note`에 "설명 없이 규칙으로 고른 결과입니다"가 온다.
- `recommendations[]`에 `group`(`first`, `check`, `excluded`), `group_reason`, `basis`, `summary`, `link`를 더한다. 시설은 `facility_group`, `subtype`, `extra`를 더하고, 좌표가 없으면 `distance_m`은 `null`이다.
- 지원 대상 원문을 받지 못했으면 `eligibility`는 `null`이다. 요약으로 대신하지 않는다.
- `PATCH /cases/{id}`에 `facts`나 `need_type` 중 하나만 오면 나머지는 지금 저장된 값을 그대로 둔다. `need_type: null`을 직접 보냈을 때만 측정 결과로 되돌린다.
- `cases`에 `facts` jsonb, `need_type` text null 컬럼을 더한다.

## 공공데이터·AI 에이전트 API

공공데이터는 서버가 미리 받아 JSON 캐시에 저장하고, 웹과 에이전트는 캐시만 읽는다. 에이전트는 도구 3종을 순서대로 호출하며, 도구 결과에 없는 내용은 답에 넣지 않고 '확인 필요'로 표시한다.

### 캐시 조회 경로

| 메서드 | 경로 | 원천 | 설명 |
| --- | --- | --- | --- |
| GET | `/welfare/services` | 중앙부처·지자체 복지서비스 | `?region=11140&target=노인&keyword=돌봄` 목록 검색 (도구 ①) |
| GET | `/welfare/services/{service_id}` | 같음 | 지원 대상, 선정 기준, 신청 방법, 문의처 (도구 ②) |
| GET | `/places/nearby` | 사회서비스 제공기관, 사회복지시설, 무료급식소 | `?lat=37.56&lng=127.01&radius_m=1500&types=provider,facility,meal` (도구 ③) |
| GET | `/weather/alerts` | 기상특보 | `?region=11140` 발효 중인 한파·폭염 특보 |
| POST | `/admin/cache/refresh` | 전체 | `{source}` 원천별 다시 받기. 하루 호출 한도 때문에 사전에 실행 |

- 캐시 응답에는 `{"cache": "live" | "sample", "fetched_at": "..."}`를 붙인다. `sample`은 인증 오류나 지연에 대비해 미리 저장한 응답 예시다.
- `resource`(민간 자원)는 쓰지 않는다. `types`에 오면 400이다.

#### 캐시 응답 형식

| 경로 | 응답 |
| --- | --- |
| `GET /welfare/services` (worker, admin) | `{items: [{source, service_id, name, summary, has_detail, cache, fetched_at}], next_cursor: null, cache, fetched_at}` |
| `GET /welfare/services/{service_id}` (worker, admin) | `{source, service_id, name, summary, org, region, target, criteria, benefit, apply: [{name, link}], contacts: [{name, value}], link, has_detail, cache, fetched_at}`. 상세를 받지 못했으면 `has_detail: false`이고 `target`, `criteria`는 `null` |
| `GET /places/nearby` (worker, admin) | `{items: [{place_id, kind, name, address, phone, lat, lng, distance_m, extra, cache, fetched_at}], next_cursor: null, cache, fetched_at}`. 좌표가 없는 곳은 빼지 않고 `distance_m: null` |
| `GET /weather/alerts` (worker, admin) | `{items: [{kind, level, starts_at, ends_at}], cache, fetched_at}`. `level`은 `한파주의보`, `한파경보`, `폭염주의보`, `폭염경보` |
| `POST /admin/cache/refresh` (admin) | `{source, cache, count, fetched_at, error}`. `source`는 `central`, `local`, `provider`, `facility`, `meal`, `weather`. `error`는 `null`, `no_key`, `auth`, `timeout`, `limit`, `upstream`, `use_command`. 실패해도 200이고 이미 저장한 자료를 지우지 않는다 |

- `places.extra`: 시설 `{kind_code, kind_name}`(종류 코드로 노인복지관, 사회복지관 등을 나눈다), 제공기관 `{services: [{type, name}]}`, 급식소 `{place, target, days, time, closed}`.
- 사회서비스 제공기관은 지역으로 거를 수 없어 전국 약 16만 건을 받아야 한다. 화면이 아니라 서버 명령으로 받는다(`use_command`).
- 목록의 `cache`는 조회한 원천 중 하나라도 `sample`이면 `sample`, `fetched_at`은 그중 가장 오래된 시각이다. 0건이어도 값을 준다.

### POST /agent/ask

복지사가 케이스 화면에서 추천을 요청할 때 부른다. `question`이 없으면 기본 질문("이 어르신에게 맞는 서비스와 인근 기관")으로 실행한다.

```json
{"case_id": 12, "question": "외출이 어려운 어르신에게 맞는 서비스는?"}
```

```json
{
  "run_id": 41,
  "answer": "최근 2주 활동이 크게 줄어 이동 지원과 식사 지원을 먼저 확인할 필요가 있습니다. ...",
  "recommendations": [
    {
      "kind": "service",
      "source": "central",
      "service_id": "WLF00000000",
      "name": "노인맞춤돌봄서비스",
      "reason": "활동 감소와 외출 어려움",
      "eligibility": {"text": "만 65세 이상 ...", "status": "needs_check"},
      "apply": "읍면동 행정복지센터 방문 신청",
      "contact": "...",
      "cited_from": {"tool": "get_service_detail", "fetched_at": "2026-12-18T21:00:00+09:00"}
    },
    {
      "kind": "place",
      "source": "facility",
      "place_id": 201,
      "name": "약수노인복지관",
      "facility_group": "노인복지관",
      "distance_m": null,
      "cited_from": {"tool": "search_nearby_places", "fetched_at": "2026-12-18T21:00:00+09:00"}
    }
  ],
  "unconfirmed": ["소득 기준 충족 여부", "장기요양등급 보유 여부"],
  "tool_calls": [
    {"tool": "search_welfare_services", "result_count": 134, "fetched_at": "2026-12-18T21:00:00+09:00"},
    {"tool": "get_service_detail", "result_count": 2},
    {"tool": "search_nearby_places", "result_count": 30, "fetched_at": "2026-12-18T21:00:00+09:00"}
  ]
}
```

- 추천 하나마다 `service_id` 또는 `place_id`와 `cited_from`이 반드시 있어야 한다. 없으면 서버가 그 추천을 버린다.
- 도구는 서버가 정해진 순서로 부른다. LLM은 도구를 고르지 않고, 정해진 후보 안에서 설명과 질문만 쓴다. `question`을 보내도 후보는 바뀌지 않고 `answer`만 달라진다.
- 자격 조건은 판정하지 않는다. `eligibility.status`는 항상 `needs_check`(복지사 확인 필요)이고 원문만 인용한다.
- 실행 결과는 `agent_runs`에 저장하고, 같은 케이스는 `GET /cases/{id}`에서 마지막 결과를 다시 보여 준다.

### 에이전트 도구 정의

| 도구 | 입력 | 출력 | 대응 경로 |
| --- | --- | --- | --- |
| ① `search_welfare_services` | `region_code`, `target`(노인 등), `keywords[]` | 서비스 ID, 이름, 한 줄 요약 목록(기본 10개, 최대 200개) | `GET /welfare/services` |
| ② `get_service_detail` | `service_id` | 지원 대상, 선정 기준, 지원 내용, 신청 방법, 문의처 원문 | `GET /welfare/services/{id}` |
| ③ `search_nearby_places` | `lat`, `lng`, `radius_m`, `types[]` | 이름, 종류, 주소, 거리, 연락처 | `GET /places/nearby` |

LLM에 넘기는 대상자 정보는 가명, 나이대, 동, 걸음 분류 결과와 평소·최근 값, 가상 이력, 전화번호 모양을 지운 보호자 메모뿐이다. 이름, 연락처, 정확한 위치는 LLM에 보내지 않고, 위치는 동 중심 좌표를 쓴다.

## DB 스키마

2026-12-19 사용자 합의 반영: **Supabase PostgreSQL + FastAPI**, 업무 테이블32개. 마이그레이션 기록 schema_migrations는 별도다. 앱은 care_app 스키마에 생성하고 Supabase 관리 스키마는 변경하지 않는다. DB를 브라우저에 직접 노출하지 않으며 기존 API 경로·요청·응답은 유지한다.

DB 구조의 단일 계약은 이 절이다. 선택 이유·트랜잭션·보관·실행 순서는 [DB 설계 v3](backend/database-design.md), [결정 기록](backend/decisions.md), [7개 모듈](backend/README.md)에 있다. RAG는 BM25 검색 근거를 사용하며 새로운 벡터 DB·임베딩 API는 이번 범위에 없다.

### 관계도


```mermaid
erDiagram
    users ||--o{ elders : worker_id
    users ||--o{ guardians : user_id
    elders ||--o{ guardians : elder_id
    elders ||--o{ consents : elder_id
    elders ||--o{ devices : elder_id
    devices ||--o{ gait_batches : device_id
    elders ||--o{ gait_profiles : elder_id
    elders ||--o{ step_cycles : elder_id
    elders ||--o{ minute_stats : elder_id
    elders ||--o{ daily_metrics : elder_id
    elders ||--o{ baselines : elder_id
    elders ||--o{ care_scores : elder_id
    elders ||--o{ cases : elder_id
    cases ||--o{ case_events : case_id
    cases ||--o{ checkins : case_id
    cases ||--o{ consults : case_id
    cases ||--o{ service_links : case_id
    elders ||--o{ elder_reports : elder_id
    users ||--o{ notifications : user_id
    notifications ||--o| notification_outbox : notification_id
    users ||--o{ push_subscriptions : user_id
    elders ||--o{ demo_runs : elder_id
    welfare_services ||--o{ rag_documents : service_ref
    places ||--o{ rag_documents : place_id
    rag_documents ||--o{ rag_chunks : document_id
    cases ||--o{ agent_runs : case_id
    agent_runs ||--o{ rag_retrievals : agent_run_id
```

`access_logs`, `weather_alerts`, `cache_status`도 아래 목록에 포함된다. 추천은 공공서비스/시설과 사건을 연결하지만 개인정보는 검색 코퍼스에 넣지 않는다.

### 컬럼·키·제약


아래의 `?`는 nullable, 생략은 NOT NULL이다. 기본값이 없는 필수 컬럼은 INSERT에서 지정한다. API가 사용하는 기존 이름을 유지한다. 타입은 아래 공통 표와 각 테이블의 표를 따른다.

### 타입과 기본값 표기

| 컬럼 종류 | SQL 타입·기본값 |
| --- | --- |
| 일반 id·외래키 | 기존 id는 serial, 대응 FK는 integer. 명시된 bigint id는 bigserial, 대응 FK는 bigint |
| 기기·공공서비스 ID | device_id, service_id, source_id는 text. 원천이 숫자처럼 보여도 정수로 바꾸지 않음 |
| 시각·날짜 | *_at, minute은 timestamptz. date/as_of/next_date/virtual_date는 date. t0_ms는 bigint |
| 상태·코드·이름·문장·해시 | text. source/role/kind/status 등의 값 목록은 CHECK로 제한 |
| 수량·순서·분·초·측정 밀리초 | integer. steps, *_min, *_ms, hz, day, total_days, ordinal, token_count, offsets, attempts 등. t0_ms/boot는 bigint 예외 |
| 비율·점수 구성값·좌표·배속 | numeric. *_pct, load_ratio_lr, *_pts, median, mad, cusum, lat, lng, speed, seconds_per_day. 총 score는 integer |
| 플래그 | boolean. valid, granted, worn, is_demo, active, gait_changed 등 |
| 구조화 필드 | jsonb. 배열은 [], 객체는 {} 기본값. nullable이라고 명시한 JSON은 SQL NULL과 빈 객체를 구분 |
| 생성 시각 | created_at/received_at/accepted_at 기본 now(). opened_at/sent_at/deadline_at/held_at/occurred_at은 서비스가 사건 시각 지정 |
| 문서 버전·hash·dedup_key | text. hash는 서버에서 계산한 SHA-256 hex. dedup_key는 업무 사건별로 안정적으로 구성 |

모든 scalar 수량은 측정하지 못하면 nullable 컬럼에 SQL NULL을 넣는다. 자동으로 0을 기본값으로 삼지 않는다. demo_runs.day·outbox.attempts처럼 실제 초기값이 0인 진행 카운터만 0이다. rag_chunks.start_offset/end_offset은 integer다. 초 단위 진행 간격은 소수 허용 여부를 서비스 입력 검증에서 고정한다.

### 4-1. 사람·권한·동의: 5개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `users` | id, role, username, password_hash, display_name, created_at, updated_at | PK id; UNIQUE username; role=worker/guardian/elder/admin |
| `elders` | id, alias, birth_year?, sex?, region_code, dong, lat?, lng?, worker_id, user_id?, virtual_history jsonb default [], is_demo bool default false, created_at, updated_at | FK worker_id/user_id→users; UNIQUE user_id(어르신 계정 1명당 대상자 1명); INDEX(worker_id, region_code); 좌표는 동 중심만, 위도·경도는 둘 다 있거나 둘 다 없음 |
| `guardians` | elder_id, user_id, relation, priority int default 1, updated_at | PK(elder_id,user_id); FK 양쪽; priority>0; INDEX(user_id,elder_id). 주 보호자는 priority, user_id 순으로 선택 |
| `consents` | id, elder_id, scope, granted bool, changed_by, changed_at | FK elder_id/changed_by; scope=gait/guardian_alert; INDEX(elder_id,scope,changed_at DESC,id DESC). 최신 행 기준, 같은 시각이면 id로 결정 |
| `access_logs` | id bigint, user_id, action, target_type, target_id, at, ip? | FK user_id; INDEX(target_type,target_id,at); 원문 메모·인증 토큰은 저장하지 않음 |

worker_id가 실제 worker 역할인지, guardians.user_id가 guardian인지 등 다른 행을 확인해야 하는 조건은 서비스 트랜잭션에서 검증한다. SQL CHECK 안에 다른 테이블을 조회하는 식을 넣지 않는다. 실명·전화번호·정확한 거주지는 저장하지 않는다.

### 4-2. 기기·보행: 7개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `devices` | device_id text, elder_id, side, fw?, key_hash, last_seen_at?, last_boot bigint?, last_seq int?, last_rssi int?, updated_at | PK device_id; FK elder_id; UNIQUE(elder_id,side); side=L/R |
| `gait_batches` | id bigint, device_id, boot bigint, seq int, t0_ms bigint, clock, hz int, samples jsonb, events jsonb, alert jsonb?, received_at, processed_at? | PK id; FK device_id; UNIQUE(device_id,boot,seq); hz=50; clock=ntp/uptime; seq>=1; INDEX(device_id,t0_ms), INDEX(received_at) |
| **`ingest_receipts`** | device_id, boot bigint, seq int, accepted_at | PK(device_id,boot,seq); FK device_id; 원시 묶음 TTL 뒤에도 중복 방지 유지 |
| `gait_profiles` | elder_id, version, window_s int, sides, stand jsonb, features jsonb, n_windows int, recorded_at, created_at | **PK(elder_id,version,window_s)**; FK elder_id; window_s>0, n_windows>0; INDEX(elder_id,window_s,created_at DESC). 같은 버전의 10초·30초 학습을 함께 저장 |
| `step_cycles` | id bigint, elder_id, side, source, heel_at, ball_at?, toe_off_at?, stance_ms?, stride_ms?, heel_to_ball_ms?, peak_heel?, peak_ball? | PK id; FK elder_id; UNIQUE(elder_id,side,source,heel_at); INDEX(elder_id,source,heel_at). 미완성 주기의 값은 null 허용 |
| `minute_stats` | elder_id, minute, side, source, steps?, still_s?, worn? bool, updated_at | PK(elder_id,minute,side,source); FK elder_id; steps>=0; still_s 0..60; INDEX(elder_id,source,minute) |
| `daily_metrics` | elder_id, date, source, valid bool, steps?, active_min?, still_max_min?, night_still_min?, stance_diff_pct?, stride_diff_pct?, stride_cv_pct?, heel_to_ball_ms?, load_ratio_lr?, gait_changed? bool, gait_out? int, gait_valid? int, wear_min?, missing_reason? jsonb, updated_at | PK(elder_id,date,source); FK elder_id; 수량·시간은 음수 금지, gait_out<=gait_valid; INDEX(elder_id,source,date DESC) |

`gait_batches`는 실제 기기 입력만 저장한다. 공개 재생은 실측 기기를 위조하지 않고 공통 `process_batch()`에서 `step_cycles`·`minute_stats`를 만든다. 실시간 버퍼는 출처·대상자·발별로 나누며 재시작 시 비워도 된다.

source는 slipper/replay/virtual이다. 실제 허용 입력은 step_cycles·minute_stats에서 slipper/replay, daily_metrics·baselines·care_scores에서 세 종류다. virtual은 is_demo 대상자에만 허용하는 서비스 검증을 둔다. gait_profiles는 실측 개인 학습용이며 replay와 섞어 쓰지 않는다.

### 4-3. 분석·업무·알림: 기존 9개 + 신규 3개 = 12개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `baselines` | elder_id, **source**, metric, as_of date, median?, mad?, n_valid_days int, status, cusum?, updated_at | **PK(elder_id,source,metric,as_of)**; FK elder_id; status=forming/ready; mad>=0; n_valid_days>=0 |
| `care_scores` | id, elder_id, **source**, computed_at, score? int, level?, trend, change_date? date, activity_pts?, stability_pts?, gap_pts?, env_pts?, evidence jsonb default [], missing jsonb default [], weights_version | FK elder_id; score 0..100; level=low/watch/high 또는 null; trend=forming/stable/sudden_drop/gradual_decline; INDEX(elder_id,source,computed_at DESC,id DESC) |
| `cases` | id, elder_id, trigger, score_id?, status, assignee_id, opened_at, closed_at?, outcome?, reasons jsonb default [], escalated_at?, escalate_reason?, **facts jsonb default 세 항목 모두 unknown, need_type?**, updated_at | FK elder_id/score_id/assignee_id; **부분 UNIQUE(elder_id) WHERE status<>'closed'**; INDEX(assignee_id,status,opened_at); UNIQUE(id,elder_id)는 복합 FK용 |
| `checkins` | id, case_id, **elder_id**, target_user_id, sent_at, deadline_at, answered_at?, result?, note?, requested_by, late_result?, late_note?, late_at?, updated_at | FK(case_id,elder_id)→cases(id,elder_id); FK target_user_id; **부분 UNIQUE(case_id) WHERE result IS NULL**; INDEX(deadline_at) WHERE result IS NULL; INDEX(target_user_id,sent_at DESC) |
| `consults` | id, case_id, worker_id, held_at, summary, decision, next_action?, next_date? | FK case_id/worker_id; summary는 앞뒤 공백 제거 후 빈 문자열 금지; decision=link/monitor/false_alarm/no_need; INDEX(case_id,held_at DESC,id DESC) |
| `service_links` | id, case_id, consult_id, source, service_id?, place_id?, name, status, requested_at?, updated_at | FK case_id/consult_id; FK(source,service_id)→welfare_services(source,service_id); FK place_id→places; 서비스/시설 중 정확히 하나만 참조; UNIQUE(case_id,source,service_id) WHERE service_id IS NOT NULL; UNIQUE(case_id,place_id) WHERE place_id IS NOT NULL |
| `elder_reports` | id, elder_id, kind, case_id?, created_at | FK elder_id/case_id; kind=ok/sick/no_meal/no_sleep/lonely/hospital/sos; INDEX(elder_id,created_at DESC,id DESC); INDEX(elder_id,created_at DESC) WHERE kind='sos' |
| `notifications` | id, user_id, kind, title, body, case_id?, created_at, read_at?, **dedup_key text**, updated_at | FK user_id/case_id; UNIQUE(user_id,dedup_key); INDEX(user_id,created_at DESC,id DESC); INDEX(user_id,read_at) |
| `push_subscriptions` | id, user_id, endpoint, p256dh, auth, created_at, updated_at | FK user_id; UNIQUE endpoint; INDEX(user_id) |
| **`case_events`** | id bigint, case_id, elder_id, source?, event_key text, trigger, text, occurred_at, created_at | FK(case_id,elder_id)→cases(id,elder_id); **UNIQUE(elder_id,event_key)**. event_key에 source 포함; INDEX(case_id,occurred_at,id) |
| **`demo_runs`** | id, elder_id, kind, dataset?, subject?, speed?, seconds_per_day?, started_at, next_tick_at?, virtual_date? date, day int default 0, total_days int, status, stopped_at?, updated_at | FK elder_id; kind=timeline/replay; status=running/completed/stopped/failed; 부분 UNIQUE(elder_id,kind) WHERE status='running'; INDEX(status,next_tick_at) |
| **`notification_outbox`** | id bigint, notification_id, status, attempts int default 0, available_at, locked_at?, completed_at?, last_error?, delivery_state jsonb default {}, updated_at | FK notification_id; UNIQUE notification_id; status=pending/processing/sent/failed/skipped; INDEX(available_at,id) WHERE status='pending' |

- `cases.facts`: ltc_grade/lives_alone/low_income 세 값, 각각 yes/no/unknown. 초기값은 모두 unknown이다.
- CHECK·부분 UNIQUE의 구체 SQL은 B01이 위 계약에 맞춰 구현한다.
- service_links.source는 서비스 참조면 central/local, 시설 참조면 provider/facility/meal이며 실제 places.kind와 같아야 한다. 서비스 키와 시설 키의 배타성은 CHECK, 시설 종류 일치는 서비스 검증으로 보장한다.
- cases.score_id가 있으면 같은 elder_id의 점수인지 검증한다. elder_reports.case_id도 같은 elder_id의 케이스여야 한다. 별도 복합 FK를 추가할 경우 참조 대상에 UNIQUE(id,elder_id)를 먼저 만든다.

`cases.trigger`는 sudden_drop/gradual_decline/threshold/posture/edge_alert/manual/sos, status는 candidate/checking/escalated/consulting/closed다. `need_type`은 mobility/outing/unstable/steady 또는 null이다. outcome은 linked/stable/declined 또는 null이다. `escalate_reason`은 기존 API 명세 목록을 그대로 사용한다.

`checkins.result`는 ok/needs_help/no_contact/no_answer/cancelled 또는 null, `late_result`는 ok/needs_help/no_contact 또는 null이다. deadline_at>sent_at, note·late_note는 최대 200자다. result가 null이면 answered_at도 null이다. late_result/late_note/late_at의 정합성은 late_note가 생략 가능하다는 점을 고려한다. 마감·현재 시각 의존 조건은 CHECK CURRENT_TIMESTAMP로 고정하지 않고 서비스에서 판정한다.

`notifications.kind`는 API의 기존 다섯 종류를 유지한다. SOS는 case_escalated, 신청 요청은 checkin_answer와 같은 종류를 억지로 재사용하지 않는다. 신청 요청은 service_links.requested_at 폴링으로 먼저 제공한다. 별도 알림 종류가 필요하면 API 계약 변경 작업으로 남긴다.

### 4-4. 공공데이터·추천: 기존 5개 + RAG 3개 = 8개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `welfare_services` | source, service_id, region_code?, name, summary?, target?, detail jsonb default {}, cache, fetched_at, updated_at | PK(source,service_id); source=central/local; INDEX(region_code,source); cache=live/sample |
| `places` | id, kind, name, address?, lat?, lng?, phone?, source_id, extra jsonb default {}, cache, fetched_at, updated_at | PK id; UNIQUE(kind,source_id); kind=provider/facility/meal; INDEX(kind,lat,lng); 좌표는 둘 다 있거나 둘 다 없음 |
| `weather_alerts` | id, region_code, kind, level, starts_at, ends_at?, fetched_at, cache, updated_at | PK id; kind=cold/heat; INDEX(region_code,starts_at); 종료 시각은 시작보다 뒤 |
| `cache_status` | source, cache, count int, fetched_at, error?, updated_at | PK source; source=central/local/provider/facility/meal/weather; count>=0; 0건도 조회 이력 저장 |
| `agent_runs` | id, case_id, requested_by, question?, answer?, recommendations jsonb default [], unconfirmed jsonb default [], tool_calls jsonb default [], model?, classification jsonb, facts jsonb, llm, input_hash, created_at, updated_at | FK case_id/requested_by; llm=ok/skipped/timeout/invalid; INDEX(case_id,created_at DESC,id DESC); INDEX(case_id,input_hash) |
| **`rag_documents`** | id bigint, source, service_id?, place_id?, section, title, content text, content_hash text, document_version text, source_url?, cache, fetched_at, created_at, active bool default true, updated_at | FK(source,service_id)→welfare_services; FK place_id→places; 서비스/시설 중 하나만 참조; UNIQUE(source,service_id,section,content_hash) WHERE service_id IS NOT NULL; UNIQUE(place_id,section,content_hash) WHERE place_id IS NOT NULL |
| **`rag_chunks`** | id bigint, document_id bigint, ordinal int, content text, start_offset int, end_offset int, tokens jsonb, token_count int, tokenizer_version text, chunker_version text, created_at | FK document_id; UNIQUE(document_id,ordinal); INDEX(document_id); ordinal>=0; start_offset>=0; end_offset>start_offset; token_count>0; content는 비어 있지 않음 |
| **`rag_retrievals`** | id bigint, agent_run_id, query text, retriever_version text, corpus_hash text, hits jsonb, retrieved_at | FK agent_run_id; INDEX(agent_run_id,retrieved_at); hits에는 당시 사용한 원문 인용과 chunk/document ID·버전·점수·서비스/시설 ID·조회시각을 스냅샷으로 보관 |

`rag_documents.section`은 summary/target/criteria/benefit/apply/facility다. source는 central/local/provider/facility/meal. 도구에 없는 원문은 생성하지 않는다. 지원 대상 원문이 없으면 target 청크도 만들지 않고 eligibility=null을 유지한다. 문서의 현재 버전은 active이며, 같은 대상·section의 active 버전이 하나만 있도록 부분 UNIQUE 인덱스를 추가한다. 서비스 키와 시설 키의 인덱스는 분리한다.

검색 메타데이터가 필요하면 FK로 원천 테이블에서 얻는다. 캐시 새로고침 시 기존 서비스 ID·시설 ID는 바꾸지 않는다. 원문 hash가 같으면 새 문서/청크를 중복 생성하지 않고 조회 메타데이터를 갱신한다. 내용이 바뀌면 기존 버전을 비활성화하고 새 버전과 청크를 한 트랜잭션으로 넣는다. 과거 내용으로 되돌아오면 같은 hash의 문서를 재활성화한다.

`content_hash`는 정규화한 원문, `document_version`은 원문 hash+chunker/tokenizer 버전에서 결정한다. `corpus_hash`는 검색 범위 내 active 문서의 ID/hash/version을 정렬해 계산한다. fetched_at·cache도 추천 재사용 입력 hash에 포함해 화면의 출처가 낡지 않게 한다.

### 수정시각·수집 품질


- 위 테이블에 명시한 updated_at은 timestamptz NOT NULL DEFAULT now()다. 원문 조회시각 fetched_at, 사건시각 occurred_at, 수신시각 received_at과 구분한다.
- B01이 공통 BEFORE UPDATE 트리거를 만든다. updated_at을 제외한 실제 컬럼이 변경될 때만 statement_timestamp()로 갱신한다. 같은 값을 재저장하는 no-op UPDATE는 시각을 바꾸지 않는다. 클라이언트가 수정시각을 임의로 지정하지 못하게 한다.
- consents·access_logs·ingest_receipts·gait_profiles·step_cycles·care_scores·consults·elder_reports·case_events·rag_chunks·rag_retrievals는 원칙적으로 추가 기록 방식이다. 사건/생성시각을 사용하며 일괄 updated_at을 강제하지 않는다. gait_batches는 processed_at으로 처리 완료를 기록한다.
- 이번 API에는 updated_since나 수정시각 cursor를 추가하지 않는다. 기존 폴링과 응답 JSON을 유지한다. updated_at 하나만으로 누락 없는 변경 스트림을 보장한다고 설명하지 않는다.
- 수집 품질은 기존 daily_metrics.wear_min·valid·missing_reason으로 관리한다. coverage_pct는 이번 DB/API에 추가하지 않는다. 자세한 계산·결측 규칙은 [수집 품질 계약](backend/data-quality.md)에 있다.
- 위 필드로 기록 부재와 활동 감소를 구분한다. 가상 이력에는 실측 수집 시간·coverage를 지어내지 않는다. 운영용 기대 착용시간이 정해져야 별도 coverage 비율을 설계할 수 있다.

## 담당 분담과 미결정 사항

각 API와 테이블에는 담당자가 한 명씩 있고, 형식을 바꾸려면 담당자가 이 문서를 먼저 고친 뒤 팀에 알린다. 아래 미결정 사항은 18일 19:00 시작 전에 제안값으로 확정하고, 바꿀 때만 다시 논의한다.

### 담당 분담(안)

| 담당 | API | 테이블 |
| --- | --- | --- |
| 오병찬(슬리퍼) | `/ingest/batch` | `devices`, `gait_batches` |
| 이기호(분석) | `/replay/*`, `/elders/{id}/metrics/*`, `/elders/{id}/score`, `/elders/{id}/heatmap` | `step_cycles`, `minute_stats`, `daily_metrics`, `baselines`, `care_scores`, `gait_profiles` |
| 박지성(공공데이터·에이전트·배포) | `/welfare/*`, `/places/nearby`, `/weather/alerts`, `/agent/ask`, `/admin/cache/refresh` | `welfare_services`, `places`, `weather_alerts`, `cache_status`, `agent_runs`, DB 생성·마이그레이션 |
| 김민성(웹·PWA) | `/auth/*`, `/me/*`, `/elders`, `/cases/*`, `/checkins/*`, `/notifications/*`, `/push/*`, `/map/risk`, `/demo/*` | `users`, `elders`, `guardians`, `consents`, `access_logs`, `cases`, `checkins`, `consults`, `service_links`, `notifications`, `push_subscriptions` |

웹 화면은 박지성·김민성이 함께 만들되, 서버 쪽 케이스·안부 API는 김민성이 맡아 박지성의 부담을 줄인다.

### 미결정 사항

| 항목 | 제안값(안) | 정할 사람 |
| --- | --- | --- |
| 1차 이상 신호 기준 시간 | 시연 2분, 운영 30분 | 오병찬 |
| 착용 판정 기준 | 뒤꿈치 FSR이 일정 값 이상인 시간이 있으면 착용. 값은 조립 후 측정해 정한다 | 오병찬 |
| 수신 끊김(`stale`) 기준 | 마지막 수신 후 10분 | 오병찬 |
| 돌봄 필요도 단계 경계 | `low` 0\~59, `watch` 60\~79(발굴 후보), `high` 80\~100(높음, 보호자 우선 유지) | 이기호 |
| 보호자 응답 마감 시간 | 시연 30초(12-18 확정), 운영은 기관과 협의 | 김민성 |
| 원시 묶음 보관 기간 | 분 통계로 바꾼 뒤 최근 6시간 | 박지성 |
| DB 위치 | **Supabase PostgreSQL (사용자 확정)** | 박지성 |
| 자원정보서비스 API | 제외(12-18 확정). 중구 자원이 아동 돌봄 1건뿐 | 박지성 |
| 시연용 가상 수혜 이력 | 운영진에게 허용 여부 확인 후 `elders.virtual_history` 사용 | 팀장 |
| 에이전트 LLM 모델 | 현장에서 제공하는 크레딧의 모델 중 도구 호출을 지원하는 것 | 박지성 |
