# P09. 서버 6단계: 대상자 조회, 시연 초기화, 하루 압축

## 1. 너의 역할과 이번 작업

너는 백엔드 개발자다. 세 가지를 만든다.

1. 복지사, 보호자, 어르신 화면이 첫 화면에서 쓰는 조회 API
2. 시연을 처음 상태로 되돌리는 기능. 리허설을 세 번 연달아 해도 결과가 같아야 한다
3. **하루 압축**: 가상 어르신 B의 이틀을 5초에 하루씩 공개해서 걸음이 급락하고, 서버가 스스로 판정해 보호자에게 묻는 것까지 보여 준다

심사위원에게 보여 주는 자료이므로 **가상 값을 실측처럼 보이게 하면 안 된다.** 점수와 판정을 직접 써 넣지 않고, 실제와 같은 계산 코드가 만들게 한다.

## 2. 먼저 읽을 파일

1. `docs/gait-signals.md` 5장과 4장 끝의 판정 규칙
2. `docs/tasks/07-elders-demo.md`
3. `docs/api-db-spec.md`의 "GET /elders 응답", "화면이 쓰는 나머지 응답 형식", "기능 명세에 맞춰 추가한 API"의 `/elders`·`/consent`·`/demo/*`·`/map/risk`
4. `docs/features/02-worker-elders.md`, `07-worker-map.md`의 G1, `08-guardian-app.md`의 H5, `09-elder-app.md`, `10-admin-demo.md`의 J1·J2·J5
5. `server/app/seed.py`, `server/app/analysis/service.py`, `server/app/cases/service.py`, `server/app/core/**`

저장소 루트의 PDF와 HWP 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

`server/app/elders/**`, `server/app/demo/**`, `server/tests/test_elders.py`, `server/tests/test_demo.py`, `data/demo/**`

## 4. 조회 API

### 4-1. 수신 상태

`elders.service.collection_status(conn, elder_id)` 하나로 정하고 모든 응답이 같은 값을 쓴다. 추천(`agent`)도 이 함수를 부르므로 이름과 인자를 바꾸지 않는다. 목록을 줄 때는 같은 규칙을 한 번의 SQL로 계산해도 된다.

| 값 | 조건 (위에서부터 본다) |
| --- | --- |
| `withdrawn` | `gait` 동의가 없음 |
| `ok` / `stale` | 기기나 실측·재생 기록이 있음. 마지막 수신이 10분 안이면 `ok` |
| `virtual` | 가상 기록만 있음 |
| `none` | 아무것도 없음 |

### 4-2. 경로

| 경로 | 역할 | 조건 |
| --- | --- | --- |
| `GET /elders` | `worker`, `admin` | 복지사는 자기 담당만. `?sort=care_score`면 점수 높은 순, 점수 없는 사람은 뒤로 |
| `GET /elders/{id}` | `worker`, `admin` | **보호자에게 열지 않는다.** 돌봄 필요도가 들어 있기 때문이다 |
| `GET /map/risk` | `worker` | `ok`나 `virtual`이 아니거나 점수가 없으면 `unscored`로만 센다. 좌표가 없으면 `null` |
| `GET /me/elders` | `guardian` | 걸음 수와 점수를 넣지 않는다. `guardian_alert` 동의가 없는 어르신은 뺀다 |
| `GET /me/today` | `elder` | 아래 참고 |
| `PUT /elders/{id}/consent` | `elder`(자기 것), `admin` | `consents`에 줄을 더한다. `guardian_alert`를 끄면 `cancel_pending_checkins()`를 부른다 |

- 나이는 출생 연도와 올해의 차이다. 출생 연도가 없으면 `null`.
- `trend`는 `analysis`가 저장한 최신 판정을 읽는다. 여기서 다시 계산하지 않는다.
- `/me/elders`의 `activity`는 명세의 규칙대로 정한다. `last_recorded_at`은 마지막 수신 시각이고, 가상 기록이면 마지막 가상 날짜의 끝이 아니라 `null`이다. `source`가 `virtual`이라는 것은 그대로 알려 준다.
- `/me/today`의 `slipper`는 `{L, R, last_received_at}`이고, **등록된 기기가 없는 발은 `null`**, 등록됐는데 최근 10초 안에 수신이 없으면 `false`다. 어르신 화면이 '끊김'과 '처음부터 없음'을 구분해야 하기 때문이다. 걸음은 오늘 기록이 없으면 `null`이지 0이 아니다.

## 5. 시연 초기화 `POST /demo/scenario/{name}` (`admin`)

`name`은 `main`만 받고 나머지는 404다. 트랜잭션 하나로 처리하고 advisory lock으로 겹치지 않게 한다.

1. 진행 중인 하루 압축을 멈춘다.
2. 가상 대상자(`is_demo`)의 케이스, 안부, 상담, 연계, 알림, 추천 기록, 점수, 기준선, 하루 지표, 걸음 기록을 FK 순서대로 지운다.
3. 시연자(9번)는 **케이스, 안부, 상담, 연계, 알림, 추천 기록만** 지운다. 걸음 기록, 하루 지표, 학습 결과(`gait_profiles`)는 남긴다. 다시 만들려면 10분 넘게 걸어야 한다.
4. 동의를 처음 상태로 되돌리는 줄을 더한다.
5. 아래 가상 기록을 넣고 `recompute()`를 부른다.
6. `{ok: true, elders: 개수}`를 돌려준다.

### 5-1. 가상 기록

`data/demo/virtual-days.json`에 두고 코드에 숫자를 흩어 놓지 않는다. 파일 첫 항목에 "시연용 가상 기록이며 실제 사람의 값이 아님"이라고 적는다. 날짜는 파일에 쓰지 않고 '며칠 전'으로 둔다. 모든 줄의 `source`는 `virtual`이다.

한 주 = `[3400, 3600, 3800, 4000, 4200, 4400, 4600]`

| 대상자 | 걸음 | 되어야 하는 상태 |
| --- | --- | --- |
| A | 한 주를 4번 + `1640, 1590, 1680` | `sudden_drop`. 보호자(`guardian2`)에게 요청이 가고, 답이 없으면 30초 뒤 `escalated` |
| B | 한 주를 4번. **나중에 공개할 이틀 `1900, 1850`은 넣지 않는다** | `stable`, 케이스 없음 |
| C | 한 주를 4번. 기기 하나를 3시간 전에 마지막으로 받은 것으로 | `stale`. 점수보다 수집 확인이 먼저 |
| D | `3900,3840,3880,3760,3800,3700,3650,3690,3560,3600,3480,3510,3400,3350,3380,3260,3200,3240,3100,3140,3020,2980,3010,2900,2860,2890,2800,2760` | `gradual_decline`. 보호자가 없어 `escalated`, `no_guardian` |
| E, F, H | 한 주를 4번, 사람마다 전체에 0.9, 1.1, 0.8을 곱함 | `stable` |
| G | 4일 | `forming`, 점수 없음 |

- 마지막 날은 어제다. B만 그저께보다 하루 더 앞(사흘 전)이 마지막이다. 공개할 이틀이 그저께와 어제가 되게 하기 위해서다.
- 나머지 지표는 평소 `stance_diff_pct 3.2, stride_diff_pct 1.9, stride_cv_pct 3.1, heel_to_ball_ms 118, still_max_min 95, gait_changed false, gait_out 0, gait_valid 4`. A의 마지막 사흘은 `7.4, 3.1, 4.8, 142, 210, true, 3, 4`, B의 공개할 이틀은 `4.8, 2.4, 3.9, 130, 210, true, 3, 4`(압축 뒤 76점 `watch`). D는 끝까지 평소 값이다. 걸음만 줄고 걸음새는 그대로인 사람이다.
- C의 기기는 시연용 가짜 기기(`DEMO-C-L`)이며 쓸 수 있는 키가 없어야 한다.

### 5-2. 처음 초기화했을 때

표의 상태가 `recompute()`의 결과로 나오는지 시험으로 확인한다. 나오지 않으면 **값을 직접 써 넣거나 걸음 수를 바꾸지 말고** 어디서 어긋나는지 알린다.

## 6. 하루 압축 `POST /demo/timeline/start` (`admin`)

`{elder_id, seconds_per_day}`. `seconds_per_day`는 2~30, 기본 5.

- 가상 대상자가 아니면 400. 공개할 날이 파일에 없으면 400. 진행 중이거나 이미 다 공개했으면 409와 "초기화한 뒤 다시 시작해 주세요".
- 시작하고 5초 뒤 첫째 날, 다시 5초 뒤 둘째 날을 공개한다. 공개할 때마다 트랜잭션 하나에서 `daily_metrics`에 한 줄을 넣고 `recompute(conn, elder_id, date, "virtual")`을 부른다. **케이스나 요청을 여기서 직접 만들지 않는다.** 판정이 만든 결과여야 한다.
- 시간은 `jobs.py`의 1초 주기 작업으로 잰다. 한 번 늦게 돌아도 하루를 건너뛰지 않는다. 시작 시각은 `time.monotonic()`으로 잰다.
- 서버가 중간에 꺼지면 멈춘 상태로 돌아온다. 이미 공개한 날은 DB에 남으므로 초기화하고 다시 시작하게 한다.
- 가상 날짜는 하루 지표의 `date`에만 쓴다. 케이스 시각, 안부 마감, 알림 시각은 모두 실제 시각이다.

`GET /demo/timeline` (`admin`, `worker`): `{running, elder_id, virtual_date, day, total_days, seconds_per_day}`. 시작 전에는 `running: false, day: 0, virtual_date: null`. 끝난 뒤에는 `running: false, day: 2`이고 마지막 가상 날짜를 유지한다.

## 7. 시험

시험에서는 시계를 흉내 내서 실제로 10초를 기다리지 않는다.

1. 초기화를 두 번 해도 줄 수와 상태가 같다. 시연자의 `step_cycles`와 `gait_profiles`는 그대로다.
2. 5-1 표의 상태가 모두 나온다.
3. B: 시작 → 첫째 날 공개 뒤 케이스 없음 → 둘째 날 공개 뒤 `sudden_drop`, 점수 80 이상, `checking`, `guardian1`에게 요청 1개
4. 초기화 → 시작 → 완료를 세 번 반복해 같은 결과
5. 진행 중에 다시 시작하면 409. 시연자로 시작하면 400
6. 보호자가 `GET /elders`와 `GET /elders/2`를 부르면 403
7. `/me/elders`에서 `guardian1`은 2번과 9번만 보이고 JSON에 걸음 수와 점수가 없음
8. 알림 동의를 끄면 기다리던 요청이 취소되고 `/me/elders`에서 빠짐
9. 동별 합계가 담당 대상자 수와 같음
10. 왼발 기기만 등록된 어르신의 `/me/today`에서 `R`이 `null`

실행: `cd server && python -m pytest -q`

## 8. 하지 말 것

- 공개 데이터 재생, 관리자 화면, 대상자 등록·수정을 만들지 않는다.
- 새 패키지를 넣지 않는다. 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.

## 9. 끝나면 보고할 것

시험의 실제 출력, 바꾼 파일, B의 둘째 날 점수와 항목별 점수, 표와 어긋난 것, 확인하지 못한 것.
