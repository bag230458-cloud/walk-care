# 화면용 예시 데이터

서버가 없을 때 화면이 혼자 도는 데 쓰는 자료와 규칙이다. 화면을 개발할 때, 그리고 **발표 중에 서버가 멈췄을 때** 쓴다. 그래서 값과 규칙이 서버의 시연 자료(`docs/prompts/P09-server-elders-demo.md` 5장)와 같아야 한다.

모두 지어낸 대상자다. 화면 위쪽에 `예시 데이터로 표시 중입니다. 모두 가상 대상자이며 실제 측정값이 아닙니다`를 항상 보여 준다.

## 1. 저장과 시간

- `localStorage`의 `gait-mock-db-4` 하나에 JSON으로 둔다. 같은 브라우저의 탭끼리는 이어지고, 다른 기기와는 이어지지 않는다.
- 저장하는 것: 케이스, 안부 요청, 상담, 연계, 추천 실행, 하루 압축을 시작한 시각, 다음 번호. 걸음 기록과 점수는 저장하지 않고 아래 표에서 계산한다.
- **요청 하나는 읽기 → 시간에 따른 변화 적용 → 처리 → 저장을 멈춤 없이(`await` 없이) 한 번에 한다.** 기다리는 시간은 그 앞에 둔다. 그래야 다른 탭이 저장한 것을 덮어쓰지 않는다.
- **바뀐 것이 있을 때만 저장한다.** 처리 앞뒤의 JSON 글을 견줘 같으면 저장하지 않는다. 탭마다 몇 초 간격으로 읽기 때문에, 읽을 때마다 다시 저장하면 다른 탭이 방금 저장한 상담이나 답이 사라진다(12-18 시험에서 확인). 처음 상태를 만든 때는 저장한다.
- 읽기에서 저장까지를 `navigator.locks.request('gait-mock-db', ...)`로 감싸 탭끼리 겹치지 않게 한다. 이 기능이 없는 환경(시험, 오래된 브라우저)에서는 그냥 처리한다.
- 시간에 따른 변화(마감, 하루 공개)는 타이머로 돌리지 않고 **읽을 때마다 지금 시각으로 계산한다.** 어느 탭이 먼저 읽어도 결과와 시각이 같다.
- 지금 시각은 함수 하나(`clock.now()`)로만 얻는다. 시험에서 바꿔 끼우기 위해서다.
- 저장된 자료를 읽다가 모양이 맞지 않으면 처음 상태로 되돌린다.

## 2. 계정

비밀번호는 비어 있지 않으면 통과한다. 없는 아이디면 `UNAUTHORIZED`와 "아이디나 비밀번호가 맞지 않습니다".

| 아이디 | 역할 | 연결된 대상자 |
| --- | --- | --- |
| `worker1` | 복지사 | 1~9 모두 |
| `guardian1` | 보호자 | 2, 9 |
| `guardian2` | 보호자 | 1 |
| `guardian3` | 보호자 | 3, 5, 6, 7 |
| `elder1` | 어르신 | 9 |
| `elder2` | 어르신 | 2 |
| `admin1` | 시연 관리 | 전체 |

로그인 화면의 바로 열기 버튼: `복지사 웹`(worker1), `보호자 앱`(guardian1), `어르신 앱 · 어르신 B`(elder2), `어르신 앱 · 시연자`(elder1), `시연 관리`(admin1).

## 3. 대상자

| id | 가명 | 나이 | 동 | 보호자 | 가상 이력 | 수신 상태 | 변화 | 점수 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 어르신 A | 78 | 신당동 | 자녀 | 노인맞춤돌봄서비스 `using` | `virtual` | `sudden_drop` | 70 |
| 2 | 어르신 B | 81 | 황학동 | 자녀 | 급식·돌봄 지원 이용 여부 `unknown` | `virtual` | `stable` → 압축 뒤 `sudden_drop` | 30 → 76 |
| 3 | 어르신 C | 84 | 약수동 | 배우자 | 없음 | `stale` (3시간 전) | `stable` | 30 |
| 4 | 어르신 D | 75 | 다산동 | 없음 | 노인맞춤돌봄서비스 `using` | `virtual` | `gradual_decline` | 29 |
| 5 | 어르신 E | 79 | 중림동 | 자녀 | 없음 | `virtual` | `stable` | 30 |
| 6 | 어르신 F | 72 | 필동 | 형제 | 없음 | `virtual` | `stable` | 30 |
| 7 | 어르신 G | 77 | 청구동 | 자녀 | 없음 | `virtual` | `forming` | 없음 |
| 8 | 어르신 H | 83 | 회현동 | 없음 | 없음 | `virtual` | `stable` | 30 |
| 9 | 시연자 | 없음 | 신당동 | 자녀 | 없음 | `ok` (방금) | `forming` | 없음 |

- 동의: `gait`는 모두 참, `guardian_alert`는 보호자가 있는 사람만 참.
- 단계: 60~79 `watch`, 80 이상 `high`, 나머지 `low`.
- `virtual`의 `last_received_at`은 `null`이다. 나이가 없으면(`null`) 화면에서 나이를 뺀다.
- C는 수신이 끊겼으므로 점수보다 `수집 상태 확인 필요`가 먼저다.

### 점수 항목

활동 변화 / 보행 안정성 / 복지 공백 / 한파·폭염. 합은 전체 점수와 같다.

| 대상자 | 점수 | 근거 문장 |
| --- | --- | --- |
| A | 39 / 16 / 15 / 0 | 최근 3일 걸음이 평소 4,000걸음에서 1,640걸음으로 59% 줄었습니다 · 좌우 접지 시간 차이가 평소 3.2%에서 7.4%로 커졌습니다 · 이용 중인 지원이 1개입니다(시연용 가상 이력) · 발효 중인 특보가 없습니다 |
| B 압축 뒤 | 35 / 11 / 30 / 0 | 최근 2일 걸음이 평소 4,000걸음에서 1,875걸음으로 53% 줄었습니다 · 좌우 접지 시간 차이가 평소 3.2%에서 4.8%로 커졌습니다 · 이용 중인 지원을 확인하지 못했습니다(시연용 가상 이력) · 발효 중인 특보가 없습니다 |
| D | 14 / 0 / 15 / 0 | 최근 7일 걸음이 평소 3,670걸음에서 2,890걸음으로 21% 줄었습니다 · 걸음새는 평소와 비슷합니다 · 이용 중인 지원이 1개입니다(시연용 가상 이력) · 발효 중인 특보가 없습니다 |
| B 처음, C, E, F, H | 0 / 0 / 30 / 0 | 걸음 수가 평소와 비슷합니다 · 걸음새는 평소와 비슷합니다 · 이용 중인 지원을 확인하지 못했습니다(시연용 가상 이력) · 발효 중인 특보가 없습니다 |
| G, 9 | 없음 | `score: null`, `components: []` |

`missing`은 항상 `["stride_length"]`, `weights_version`은 `demo-1`.

## 4. 일별 기록

한 주 = `[3400, 3600, 3800, 4000, 4200, 4400, 4600]`. 응답은 마지막 날까지 28일이고, 기록이 없는 날은 `valid: false`, 값은 모두 `null`, `missing_reason: {"all": "no_data"}`다.

| 대상자 | 걸음 (오래된 날부터) | 마지막 날 | 기준선 | `change_date` |
| --- | --- | --- | --- | --- |
| A | 한 주 × 4 + `1640, 1590, 1680` | 어제 | 4000 | 사흘 전 |
| B 처음 | 한 주 × 4 | 사흘 전 | 4000 | 없음 |
| B 첫째 날 공개 | + `1900` | 그저께 | 4000 | 없음 |
| B 둘째 날 공개 | + `1900, 1850` | 어제 | 4000 | 그저께 |
| C, E, F, H | 한 주 × 4에 1.0, 0.9, 1.1, 0.8을 곱함 | 어제 | 4000, 3600, 4400, 3200 | 없음 |
| D | `3900, 3840, 3880, 3760, 3800, 3700, 3650, 3690, 3560, 3600, 3480, 3510, 3400, 3350, 3380, 3260, 3200, 3240, 3100, 3140, 3020, 2980, 3010, 2900, 2860, 2890, 2800, 2760` | 어제 | 3670 | 14일 전 |
| G | 마지막 4일만 `3900, 4100, 3800, 4000` | 어제 | 없음 (`forming`) | 없음 |
| 9 | 오늘만 `1240` | 오늘 | 없음 (`forming`) | 없음 |

- 나머지 지표: 평소는 `stance_diff_pct 3.2, stride_diff_pct 1.9, stride_cv_pct 3.1, heel_to_ball_ms 118, active_min 걸음÷35, still_max_min 95, night_still_min 380, gait_changed false, gait_out 0, gait_valid 4`. A의 마지막 사흘은 차례로 `7.4, 3.1, 4.8, 142, 걸음÷35, 210, 380, true, 3, 4`, B의 공개한 이틀은 `4.8, 2.4, 3.9, 130, 걸음÷35, 210, 380, true, 3, 4`.
- 9번의 `gait_changed`는 `null`이다. `load_ratio_lr`과 `stride_length`는 모두 `null`이고 이유는 `saturated`, `unverified`.
- `source`는 9번만 `slipper`, 나머지는 `virtual`.
- `baseline.metrics`는 평소 값 `{stance_diff_pct: 3.2, stride_diff_pct: 1.9, stride_cv_pct: 3.1, heel_to_ball_ms: 118}`, `forming`이면 모두 `null`.
- 시간대별 활동은 9번만 있다. 0시부터 `[0,0,0,0,0,0,0,60,140,90,180,220,110,60,40,80,120,90,50,0,0,0,0,0]`(합 1,240). 나머지는 24개 모두 `null`이다. 가상 기록에는 시간대별 값을 지어내지 않는다.

## 5. 실시간 값 (`GET /elders/{id}/live`)

- 9번만 값이 있다. `hz: 20`, `window_s: 10`, 발마다 200개. 나머지는 `L`, `R`, `deviation`이 `null`이다. 왼발과 오른발은 반 걸음 어긋난다. 뒤꿈치가 먼저, 발볼이 나중에 올라가는 매끄러운 봉우리(꼭대기 1,900~2,500, 바닥 60)를 걸음 간격마다 반복한다.
- 20초마다 `normal`(걸음 간격 1.10초) → `changed`(1.64초) → `normal`이 바뀐다. 상태는 벽시계로 정해 모든 탭이 같다. 파형의 간격도 함께 바뀐다.

| key | 이름 | 평소 | `normal`일 때 | `changed`일 때 |
| --- | --- | --- | --- | --- |
| `L.stride_ms` | 왼발 걸음 간격 | 1110 | 1100 | 1640 (`out`) |
| `R.stride_ms` | 오른발 걸음 간격 | 1105 | 1110 | 1630 (`out`) |
| `L.stance_ms` | 왼발이 닿아 있는 시간 | 680 | 690 | 1080 (`out`) |
| `R.stance_ms` | 오른발이 닿아 있는 시간 | 675 | 670 | 1060 (`out`) |
| `L.heel_to_ball_ms` | 왼발 뒤꿈치에서 발볼까지 | 120 | 118 | 190 (`out`) |
| `LR.stance_diff_pct` | 좌우 닿는 시간 차이 | 3.0 | 3.1 | 4.0 |

단위는 `ms`와 `%`다.

## 6. 처음 케이스

| id | 대상자 | 상태 | 이유 | 안부 요청 |
| --- | --- | --- | --- | --- |
| 12 | A | `escalated`, `no_answer` | `sudden_drop` "걸음이 이틀 연속 크게 줄었음", 40분 전 | 서버가 보호자에게 40분 전 요청, 30초 뒤 `no_answer` |
| 14 | D | `escalated`, `no_guardian`, `skipped_guardian: true` | `gradual_decline` "2주 동안 걸음이 조금씩 줄었음", 26시간 전 | 없음 |

B는 케이스 없이 시작한다. 세 가지 확인(`facts`)은 모두 `unknown`이다.

## 7. 하루 압축

`POST /demo/timeline/start`에서 시작 시각 `t`를 저장한다. 대상은 B(2번)만이고 다른 사람이면 `VALIDATION`. 진행 중이거나 이미 끝났으면 `CONFLICT` "초기화한 뒤 다시 시작해 주세요".

- `t + 5초`: 첫째 날 공개. 아무 판정도 나지 않는다.
- `t + 10초`: 둘째 날 공개. `sudden_drop`이 되고 케이스와 보호자 요청이 생긴다. 요청의 `sent_at`은 `t + 10초`, 마감은 `t + 40초`다. 이유는 "걸음이 이틀 연속 크게 줄었음".
- `GET /demo/timeline`: `{running, elder_id, virtual_date, day, total_days: 2, seconds_per_day: 5}`. 시작 전에는 `running: false, elder_id: 2, day: 0, virtual_date: null`, 끝난 뒤에는 `running: false, day: 2`.

## 8. 상태 전환

- **어르신의 보고**(`POST /me/reports`)와 **보호자의 신청 요청**은 `docs/api-db-spec.md`의 '계획서 비교 뒤 추가한 API'를 그대로 따른다. 저장소에 `reports`를 더하고 이름을 `gait-mock-db-5`로 바꾼다(`v: 5`). 처음에는 보고가 없다. 초기화하면 지워진다.
- 추천에 무료급식소를 넣는다. `data/place-samples.json`의 `meals`를 어르신 동의 중심(`dong_centers`)에서 잰 직선거리 순으로 3km 안에서 3곳까지, 걸음이 줄어든 두 방향에서만. `facility_group: "무료급식소"`, `group: "check"`, `group_reason: "다른 구 주민도 이용할 수 있는지 확인 필요"`. 시설은 같은 파일의 `facility_points`에 있는 3곳만 거리를 재고 나머지는 `distance_m: null`이다. 종류마다 거리가 있는 것을 가까운 순으로 먼저 둔다.
- `GET /elders/{id}/heatmap`은 예시 데이터에서 `NOT_FOUND`다. 공개 재생 자료가 준비되지 않았기 때문이다.
- `empty_sources`는 항상 `[{name: "민간 자원", text: "중구 어르신 대상 0건(자원정보서비스)", fetched_at: "2026-12-18T21:00:00+09:00"}]`.

- 안부 요청의 마감이 지나면 `result: "no_answer"`로 닫고, 케이스가 `checking`이면 `escalated`로 바꾸고 `escalated_at`은 **마감 시각**, `escalate_reason`은 `no_answer`다.
- 답 `ok`: 케이스는 `checking` 그대로. `needs_help`, `no_contact`: `checking`이면 `escalated`로 바꾸고 이유를 적는다. `consulting`이면 상태를 바꾸지 않는다.
- 마감 뒤의 답은 `late_result`, `late_note`, `late_at`에 넣고 `{id, status: "late", result}`로 답한다. 이미 답했거나 늦은 답이 있거나 케이스가 종결됐으면 `CONFLICT`.
- 복지사가 요청(`{target, deadline_s}`): 기다리는 요청이 있거나 종결한 케이스면 `CONFLICT`. `candidate`만 `checking`이 된다. 그 밖의 상태는 그대로다. 보호자가 없으면 `CONFLICT`.
- 상담 저장: `link`·`monitor`면 `consulting`, `false_alarm`·`no_need`면 `closed`. 상담 내용이 비었거나 `next_date`가 오늘보다 앞이면 `VALIDATION`. 종결한 케이스면 `CONFLICT`. 종결될 때 기다리던 안부 요청은 `cancelled`가 된다.
- `services`마다 연계(`service_links`)를 하나 만든다. 같은 서비스나 시설이 이 케이스에 이미 있으면 새로 만들지 않는다.
- 연계 변경은 `docs/features/06-worker-consult.md` F3 표의 전환만 된다. 나머지는 `CONFLICT`.
- 종결(`{status: "closed", outcome}`): `consulting`일 때만 된다. 아니면 `CONFLICT`. `outcome`은 `linked`, `stable`, `declined`.

## 9. 경로

| 경로 | 주의할 것 |
| --- | --- |
| `POST /auth/login`, `GET /me` | 2장 |
| `GET /elders`, `/elders/{id}` | 점수 높은 순, 점수 없는 사람은 뒤. `open_case_id`는 저장된 케이스에서 찾는다 |
| `GET /elders/{id}/metrics/daily`, `/metrics/hourly`, `/score`, `/live`, `/heatmap` | 3~5장 |
| `GET /map/risk` | `ok`나 `virtual`이 아니거나 점수가 없으면 `unscored`. `lat`, `lng`는 `null` |
| `GET /cases`, `/cases/{id}`, `PATCH /cases/{id}` | `last_run`은 실행한 적이 있을 때만. `facts`는 온 항목만 바꾼다 |
| `POST /cases/{id}/checkins`, `GET /cases/{id}/consults`, `POST /cases/{id}/consults` | 8장 |
| `PATCH /service-links/{id}` | 8장 |
| `GET /checkins`, `POST /checkins/{id}/answer` | 로그인한 사람에게 온 것만. `last`는 명세대로 |
| `GET /me/elders`, `/me/today` | 걸음 수와 점수를 보호자에게 주지 않는다. `elder1`은 걸음 1240, `slipper: {L: true, R: true}`. `elder2`는 `steps: null`, `slipper: {L: null, R: null}` |
| `POST /agent/ask` | 0.9초 기다린 뒤 답한다. 10장 |
| `POST /demo/timeline/start`, `GET /demo/timeline`, `POST /demo/scenario/main` | 7장. 초기화는 처음 상태로 |

역할이 다르면 `FORBIDDEN`, 없는 경로는 `NOT_FOUND`. 요청마다 0.08초 기다린다.

### 발바닥 압력 (`/heatmap`)

`dataset`, `subject`는 `null`, `hz: 20`, 26개 프레임. 왼발 기준 18개 점(안쪽이 x=1, 발끝이 y=0):

`[.72,.07] [.5,.09] [.35,.13] [.24,.18] [.7,.25] [.52,.25] [.36,.28] [.22,.33] [.62,.38] [.42,.41] [.25,.46] [.3,.57] [.24,.66] [.42,.7] [.36,.81] [.56,.81] [.36,.91] [.56,.91]`

걸음 위상이 0에서 0.62까지 갈 때 힘이 뒤꿈치(y .95)에서 발끝(y .10)으로 옮겨 가고, 그 뒤로는 0이다. 오른발은 반 걸음 늦다. 실제 기록이 아니라 모양만 보여 주는 예시다.

## 10. 추천

분류와 후보 나누기는 [`service-matching.md`](service-matching.md)의 규칙으로 실제로 계산한다. LLM은 부르지 않으므로 설명은 방향별로 아래 글을 쓴다. 응답은 `llm: "ok"`, `note: "예시 설명입니다. 실제 AI가 쓴 글이 아닙니다"`.

| 방향 | `answer` |
| --- | --- |
| `mobility` | 걸음이 크게 줄고 걸음새도 평소와 달라졌습니다. 밖으로 나오시기 어려운지 먼저 묻고, 집으로 찾아가는 지원부터 확인해 보세요. |
| `outing` | 걸음새는 평소와 같은데 걸음이 줄었습니다. 나가지 않게 된 까닭을 묻고, 밖에서 사람을 만날 기회를 함께 찾아보세요. |
| `unstable` | 걸음 수는 그대로인데 걸음새가 평소와 달라졌습니다. 신발이 바뀌었는지, 불편한 곳이 있는지 먼저 물어보세요. |
| `steady` | 평소와 큰 차이가 없습니다. 점수가 오른 다른 까닭이 있는지 여쭤보세요. |

이용 중인 지원이 있으면 뒤에 "○○는 이미 이용 중입니다."를, 이용 여부를 모르는 지원이 있으면 "새로 권하기 전에 지금 받고 있는 지원이 있는지 먼저 확인하세요."를 붙인다.

### 비교 표 (`signals`)

| key | 이름 | 단위 |
| --- | --- | --- |
| `steps` | 하루 걸음 수 | 걸음 |
| `stance_diff_pct` | 좌우 발이 닿는 시간 차이 | % |
| `stride_cv_pct` | 걸음 간격의 들쭉날쭉함 | % |
| `heel_to_ball_ms` | 뒤꿈치에서 발볼까지 걸린 시간 | ms |
| `still_max_min` | 가장 오래 움직이지 않은 시간 | 분 |

`before`는 비교 기간 앞 유효일 최대 28일의 중앙값(걸음 수만 기준선), `after`는 비교 기간의 중앙값이다. `worse`는 걸음 수가 `trend`나 20% 감소로 줄어들었을 때, 걸음새 세 줄이 20% 이상 커졌을 때, 정지 시간이 180분 이상이면서 50% 넘게 늘었을 때 참이다. 비교 기간은 급락이면 `change_date`부터, 아니면 최근 7유효일이고 `period_label`에 그 날 수를 적는다. 짝수 개의 중앙값은 가운데 두 값의 평균이다.

### 나눈 이유 (`group_reason`)

| 확인할 것 | 모름 | 예 (조건이 아니요일 때) | 아니요 (조건이 예일 때) |
| --- | --- | --- | --- |
| `ltc_grade` | 장기요양등급 확인 필요 | 장기요양등급이 있어 함께 이용할 수 없음 | 장기요양등급이 없음. 필요하면 등급 신청부터 안내 |
| `lives_alone` | 혼자 사시는지 확인 필요 | | 혼자 사시는 분이 기본 대상 |
| `low_income` | 기초연금·수급 여부 확인 필요 | | 소득 기준이 맞는지 동 주민센터 확인 필요 |
| `worker_judgement` | 상담 뒤 복지사가 판단 | | |

`low_income`의 '아니요'는 `excluded`가 아니라 `check`다. 이미 이용 중이면 `이미 이용 중 (시연용 가상 이력)`. 확인할 것이 여럿이면 `, `로 잇는다. `first`는 `null`이다.

`unconfirmed`는 문장 목록이다: 모르는 세 질문(`장기요양등급이 있는지`, `혼자 사시는지`, `기초연금·수급 여부`), 이력이 `unknown`인 지원(`급식·돌봄 지원을 이용 중인지`), 지원 대상 원문이 없는 서비스(`재가급여의 지원 대상 원문을 받지 못함`).

### 확인용 정답

모든 답이 `unknown`일 때 서비스의 순서와 그룹이다. 시설은 방향별 목록 그대로이고 재가노인복지시설만 `check`, 나머지는 `first`다.

| 대상자 | 방향 | `safety` | 서비스 (순서대로) |
| --- | --- | --- | --- |
| A | `mobility` | 참 | 응급안전안심 `check`, 노인맞춤돌봄 **`excluded`(이미 이용 중)**, 재가급여 `check`, 복지용구 `check`, 중림데이케어 `check` |
| B (압축 뒤) | `mobility` | 참 | 응급안전안심, 노인맞춤돌봄, 재가급여, 복지용구, 중림데이케어 모두 `check` |
| D | `outing` | 거짓 | 노인맞춤돌봄 **`excluded`(이미 이용 중)**, 노인일자리 `check`, 안부살핌 우편 `check`, 심리상담 `check` |

B에서 `ltc_grade: "yes"`로 바꾸면 노인맞춤돌봄은 `excluded`, 재가급여·복지용구·중림데이케어는 `first`가 된다.

## 11. 함께 쓰는 자료 파일

서버와 화면이 같은 파일을 쓴다. 저장소에 파일이 있으면 그것을 쓰고 고치지 않는다. 없으면 아래 내용으로 만든다. **손으로 옮겨 적지 말고 이 문서에서 코드 블록을 잘라 저장한다.** 내용이 다르면 `data/`의 파일이 기준이다.

### `data/service-matching.json`

```json
{
  "version": "demo-1",
  "thresholds": { "recent_days": 7, "mad_z": 3.5, "min_change_pct": 20, "unstable_metrics": 2, "still_min": 180, "still_change_pct": 50 },
  "facts": [
    { "key": "ltc_grade", "question": "장기요양등급이 있나요?", "why": "있으면 재가급여, 없으면 노인맞춤돌봄서비스로 갈립니다" },
    { "key": "lives_alone", "question": "혼자 사시나요?", "why": "응급안전안심서비스를 먼저 볼지 정합니다" },
    { "key": "low_income", "question": "기초연금이나 기초생활수급을 받으시나요?", "why": "노인맞춤돌봄서비스의 소득 기준입니다" }
  ],
  "types": {
    "mobility": {
      "activity_down": true, "unstable": true,
      "label": "걸음이 줄고 걸음새도 평소와 달라졌습니다", "direction": "집으로 찾아가는 지원",
      "services": ["WLF00001093", "WLF00003191", "WLF00003248", "WLF00000103", "WLF00002518"],
      "facilities": ["재가노인복지시설", "사회복지관"],
      "questions": ["걷다가 넘어지거나 어디 아프신 적이 있나요?", "요즘 식사와 장보기는 어떻게 하고 계세요?"]
    },
    "outing": {
      "activity_down": true, "unstable": false,
      "label": "걸음새는 그대로인데 걸음이 줄었습니다", "direction": "밖에서 사람을 만나는 지원",
      "services": ["WLF00003191", "WLF00001155", "WLF00006237", "WLF00005567"],
      "facilities": ["노인복지관", "사회복지관", "노인일자리지원기관", "노인교실"],
      "questions": ["자주 가시던 곳에 안 나가게 된 까닭이 있나요?", "요즘 누구와 자주 이야기하세요?"]
    },
    "unstable": {
      "activity_down": false, "unstable": true,
      "label": "걸음 수는 그대로인데 걸음새가 평소와 달라졌습니다", "direction": "건강 확인과 넘어짐 예방",
      "services": ["WLF00003191", "WLF00000103"],
      "facilities": ["노인복지관", "사회복지관"],
      "questions": ["신발이나 슬리퍼가 바뀌었나요?", "걸을 때 불편한 곳이 있나요?"]
    },
    "steady": {
      "activity_down": false, "unstable": false,
      "label": "평소와 큰 차이가 없습니다", "direction": "새 제안 없이 지켜보기",
      "services": [], "facilities": [],
      "questions": ["점수가 오른 다른 까닭이 있는지 여쭤보세요"]
    }
  },
  "safety_services": ["WLF00001093"],
  "services": {
    "WLF00003191": { "why": "안부 확인, 가사, 외출 동행을 함께 지원", "requires": { "ltc_grade": "no", "low_income": "yes" }, "basis": "장기요양등급이 있으면 함께 이용할 수 없음" },
    "WLF00001093": { "why": "움직임이 없거나 응급할 때 알려 주는 장비를 집에 설치", "requires": { "lives_alone": "yes" }, "basis": "혼자 사는 어르신이 기본 대상. 노인 2인 가구는 별도 기준" },
    "WLF00003248": { "why": "방문요양과 주야간보호로 일상생활을 도움", "requires": { "ltc_grade": "yes" }, "basis": "장기요양등급이 있어야 이용" },
    "WLF00000103": { "why": "보행보조차, 안전손잡이 같은 용구를 지원", "requires": { "ltc_grade": "yes" }, "basis": "장기요양등급이 있어야 이용" },
    "WLF00002518": { "why": "낮 동안 머물며 돌봄과 재활을 받는 중구 시설", "requires": { "ltc_grade": "yes" }, "basis": "장기요양 1~5등급 또는 인지지원등급" },
    "WLF00001155": { "why": "다시 밖으로 나갈 일과 만남을 만듦", "requires": { "low_income": "yes" }, "basis": "사업 유형마다 조건이 다름" },
    "WLF00006237": { "why": "집배원이 정기적으로 찾아가 안부를 확인", "requires": { "lives_alone": "yes" }, "basis": "사회적 고립가구 대상. 중구 시행 여부 확인 필요" },
    "WLF00005567": { "why": "기분이 가라앉아 외출이 준 경우의 상담", "requires": { "worker_judgement": "yes" }, "basis": "보행만으로는 알 수 없어 상담 뒤에 판단" }
  },
  "facility_requires": { "재가노인복지시설": { "ltc_grade": "yes" } },
  "facility_groups": {
    "010301": "노인복지관", "010303": "노인교실", "060101": "사회복지관", "010401": "재가노인복지시설", "010701": "노인일자리지원기관"
  }
}
```

### `data/public-samples.json`

2026-12-17에 받은 공공데이터에서 규칙에 쓰는 서비스 8개와 중구 시설 30곳만 뽑은 것이다. 지원 대상 원문은 1개만 있다.

```json
{
  "fetched_at": "2026-12-17T00:00:00+09:00",
  "services": {
    "WLF00005567": {"name": "정신건강 심리상담 바우처사업", "source": "central", "summary": "우울·불안 등 정서적 어려움으로 인해 심리상담이 필요한 국민에게 전문적인 심리상담 서비스를 제공합니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00005567&wlfareInfoReldBztpCd=01", "org": "보건복지부", "contact": "129", "target": null, "apply": null},
    "WLF00001155": {"name": "노인일자리 및 사회활동 지원사업", "source": "central", "summary": "활기차고 건강한 노후생활을 영위할 수 있도록 다양한 일자리를 제공하고 사회활동을 지원하여 노인 복지 향상에 기여합니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00001155&wlfareInfoReldBztpCd=01", "org": "보건복지부", "contact": "1544-3388", "target": null, "apply": null},
    "WLF00003191": {"name": "노인맞춤돌봄서비스", "source": "central", "summary": "일상생활 영위가 어려운 취약노인에게 적절한 돌봄서비스를 제공하여 안정적인 노후생활 보장, 노인의 기능·건강 유지 및 악화 예방을 지원합니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00003191&wlfareInfoReldBztpCd=01", "org": "보건복지부", "contact": "129", "target": null, "apply": null},
    "WLF00001093": {"name": "독거노인·장애인 응급안전안심서비스", "source": "central", "summary": "안전의 사각지대에 있는 노인과 장애인이 응급상황을 인지하고 응급상황에 대처할 수 있도록 안전대책을 마련하여 지역사회 예방적 돌봄을 지원합니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00001093&wlfareInfoReldBztpCd=01", "org": "보건복지부", "contact": "129", "target": null, "apply": null},
    "WLF00003248": {"name": "재가급여", "source": "central", "summary": "독립적인 일상 생활이 어려운 노인과, 노인부양가정에 필요한 각종 서비스를 제공하여 건강하고 안정된 생활을 돕고 부양에 대한 부담을 줄여줍니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00003248&wlfareInfoReldBztpCd=01", "org": "보건복지부", "contact": "1577-1000", "target": null, "apply": null},
    "WLF00000103": {"name": "노인장기요양보험 복지용구 급여", "source": "central", "summary": "장기요양 수급자에게 일상생활 또는 신체활동 지원 및 인지 기능의 유지 향상에 필요한 용구를 제공합니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00000103&wlfareInfoReldBztpCd=01", "org": "보건복지부", "contact": "1577-1000", "target": null, "apply": null},
    "WLF00006237": {"name": "안부살핌 우편서비스 사업", "source": "central", "summary": "1인 가구 증가, 사회적 관계망 약화 등 사회적 고립가구에 대한 선제적 발굴을 통한 신속한 대응과 지원으로 촘촘한 복지안전망을 구축하고자 합니다.", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00006237&wlfareInfoReldBztpCd=01", "org": "행정안전부", "contact": "주소지 관할 지자체", "target": null, "apply": null},
    "WLF00002518": {"name": "구립중림어르신데이케어센터 운영", "source": "local", "summary": "고령화 사회를 맞이하여 날로 증가되고 있는 노인성 질환 어르신의 주야간 보호를 통한 복지행정 구현", "link": "https://www.bokjiro.go.kr/ssis-tbu/twataa/wlfareInfo/moveTWAT52011M.do?wlfareInfoId=WLF00002518&wlfareInfoReldBztpCd=02", "org": "서울특별시 중구 복지환경국 어르신장애인복지과", "contact": "02-3396-5373", "target": "장기요양등급1~5등급, 인지지원등급 보유 어르신", "apply": "방문, 전화"}
  },
  "facilities": [
    {"name": "(사)대한노인회중구지회부설노인교실", "group": "노인교실", "subtype": null, "source_id": "C0000006480", "id": 301},
    {"name": "근화노인교실", "group": "노인교실", "subtype": null, "source_id": "C0000006552", "id": 302},
    {"name": "약수노인복지관", "group": "노인복지관", "subtype": null, "source_id": "C0000006474", "id": 303},
    {"name": "서울중구시니어클럽", "group": "노인일자리지원기관", "subtype": null, "source_id": "C0608360967", "id": 304},
    {"name": "신당종합사회복지관", "group": "사회복지관", "subtype": null, "source_id": "C0000006475", "id": 305},
    {"name": "유락종합사회복지관", "group": "사회복지관", "subtype": null, "source_id": "C0000006483", "id": 306},
    {"name": "중림종합사회복지관", "group": "사회복지관", "subtype": null, "source_id": "C0119005683", "id": 307},
    {"name": "(A)비지팅엔젤스 서울중구방문요양지점", "group": "재가노인복지시설", "subtype": "방문요양", "source_id": "C0303716029", "id": 308},
    {"name": "구립중림어르신데이케어센터", "group": "재가노인복지시설", "subtype": "주야간보호", "source_id": "C0188730685", "id": 309},
    {"name": "남산재가방문요양", "group": "재가노인복지시설", "subtype": "방문요양", "source_id": "C0606726045", "id": 310},
    {"name": "신당데이케어센터", "group": "재가노인복지시설", "subtype": "주야간보호", "source_id": "C0104517481", "id": 311},
    {"name": "자식도리재가방문센터", "group": "재가노인복지시설", "subtype": "방문요양", "source_id": "C0609722581", "id": 312},
    {"name": "정담 재활 주야간보호센터", "group": "재가노인복지시설", "subtype": "주야간보호", "source_id": "C0209892366", "id": 313},
    {"name": "가연재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609579956", "id": 314},
    {"name": "남산실버복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0000006539", "id": 315},
    {"name": "다온재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0608898151", "id": 316},
    {"name": "맘으로재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0608497829", "id": 317},
    {"name": "봄날재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0297770814", "id": 318},
    {"name": "서울시 중구 재가노인복지기관", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609420174", "id": 319},
    {"name": "스마일재가노인복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0608048615", "id": 320},
    {"name": "실버케어재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609796708", "id": 321},
    {"name": "아크시니어케어 서울남산센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609614177", "id": 322},
    {"name": "안토재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609771003", "id": 323},
    {"name": "예당재가노인복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609712288", "id": 324},
    {"name": "중구도솔재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0609254604", "id": 325},
    {"name": "중구행복돌봄센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0287567305", "id": 326},
    {"name": "토브재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0608170025", "id": 327},
    {"name": "포시즌재가복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0608129492", "id": 328},
    {"name": "헤븐리재가노인복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0608129317", "id": 329},
    {"name": "형제커뮤니티재가노인복지센터", "group": "재가노인복지시설", "subtype": null, "source_id": "C0290821310", "id": 330}
  ]
}
```
