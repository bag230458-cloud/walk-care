# P07. 서버 4단계: 하루 지표, 걸음 감소 판정, 돌봄 필요도

## 1. 너의 역할과 이번 작업

너는 통계에 밝은 백엔드 개발자다. 1분 통계와 걸음 기록을 하루 단위로 모으고, 그 사람의 지난 기록과 비교해 걸음이 **급락**했는지 **서서히 줄었는지** 판정하고, 0~100의 돌봄 필요도를 근거 문장과 함께 계산한다.

판정 결과에 따라 보호자에게 실제로 안부 요청이 간다. 기록이 없는 날을 0걸음으로 보거나 같은 일로 두 번 물으면 안 된다.

## 2. 먼저 읽을 파일

1. `docs/gait-signals.md` 1장, 4장(특히 "걸음 감소를 판정하는 규칙"), 5장. **판정의 기준이다**
2. `docs/api-db-spec.md`의 `/metrics/daily`, `/score`, `/metrics/hourly` 응답과 "기능 명세에 맞춰 추가한 API"의 같은 경로, `daily_metrics`·`baselines`·`care_scores` 테이블
3. `CLAUDE.md`의 "꼭 지킬 구현 규칙"과 "분석 기준"
4. `docs/features/03-worker-detail.md`의 C1, C2, C3, C6
5. `server/app/analysis/**`(앞 단계에서 만든 것), `server/app/core/**`

저장소 루트의 PDF와 HWP 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

`server/app/analysis/**`(단, `gait.py`와 `posture.py`는 고치지 않는다), `server/tests/test_metrics.py`. 걸음 감소 판정은 `analysis/trend.py`에 **DB를 쓰지 않는 순수 함수**로 둔다.

## 4. 구현 조건

### 4-1. 하루 지표

`recompute(conn, elder_id, date, source)`가 `daily_metrics` → `baselines` → `care_scores` 순서로 계산한다.

| 컬럼 | 계산 |
| --- | --- |
| `steps` | `minute_stats.steps`의 합. 왼발과 오른발을 더한다. 한 발만 기록했으면 그 발만 더하고 `missing_reason.steps = "one_side"` |
| `wear_min` | 어느 한 발이라도 `worn`인 분의 수 |
| `valid` | `wear_min ≥ 60` (안) |
| `active_min` | 걸음이 1 이상인 분의 수. 두 발을 겹쳐 세지 않는다 |
| `still_max_min` | 신고 있으면서 걸음이 0이고 `still_s ≥ 50`인 분이 가장 길게 이어진 길이 |
| `night_still_min` | 같은 기준으로 전날 22시~그날 6시의 분 수 |
| `stance_diff_pct`, `stride_diff_pct` | 발마다 중앙값을 구해 \|왼 − 오\| ÷ 평균 × 100. 한 발이면 `null`, `one_side` |
| `stride_cv_pct` | 발마다 걸음 간격의 표준편차 ÷ 평균 × 100을 구해 평균 |
| `heel_to_ball_ms` | 전체 중앙값 |
| `load_ratio_lr` | `peak_heel`·`peak_ball`의 5% 이상이 4000을 넘으면 `null`, `saturated`. 아니면 왼발 비율 |
| `gait_changed`, `gait_out`, `gait_valid` | 30초용 학습 결과로 그날 구간을 판정. `gait_valid`는 구간이 3개 이상 계산된 묶음 수, `gait_out`은 그 중앙값이 벗어난 묶음 수, `gait_changed`는 `gait_valid ≥ 2`일 때 `gait_out ≥ 2`. 학습 결과가 없거나 모자라면 `null` |
| `stride_length` (응답에만) | 항상 `null`, `unverified` |

- 기록이 없는 날은 `valid: false`, 값은 모두 `null`, `missing_reason: {"all": "no_data"}`다. **0을 넣지 않는다.** 걸음은 60분 미만으로 신은 날에도 계산하되 판정에는 쓰지 않는다.
- `source`가 `virtual`이면 하루 지표를 새로 계산하지 않는다. 이미 들어 있는 줄을 그대로 두고 기준선과 점수만 계산한다.
- 서로 다른 `source`를 한 계산에 섞지 않는다.

### 4-2. 걸음 감소 판정: `trend.judge(days) -> Trend`

입력은 날짜순 유효일의 `(date, steps)` 목록이고, 결과는 `{trend, change_date, baseline, mad, n_valid, cusum}`다. `docs/gait-signals.md` 4장의 규칙을 그대로 구현한다. 순서가 중요하므로 다시 적는다.

1. 유효일을 앞에서부터 하나씩 본다. 처음 5일은 기준선 재료로만 쓴다. 5일이 안 되면 `forming`.
2. 그날보다 앞선 기준선 재료의 최근 28일로 중앙값과 MAD를 구한다. MAD는 중앙값의 5%보다 작아지지 않게 한다.
3. `z = 0.6745 × (걸음 − 중앙값) ÷ MAD ≤ −3.5`면 낮은 날이다. 다만 이어지는 낮은 날의 **첫날**은 직전 3유효일 중앙값의 75% 이하여야 한다. 서서히 줄어든 것을 급락으로 부르지 않기 위해서다.
4. 낮은 날이 이틀 이어지면 `sudden_drop`이고 `change_date`는 첫날이다. 급락한 날은 기준선 재료에 넣지 않는다.
5. 낮은 날이 하루로 끝나면 그날도 재료에 넣고 계속한다. 급락 중에 이틀 연속 낮지 않으면 급락을 끝내고 그 이틀을 재료에 넣는다.
6. 끝까지 봤을 때 급락이 아니면 점진 하락을 본다. 재료의 최근 14일과 그 앞 최대 28일(5일 이상)을 비교한다. `S = max(0, S + (중앙값 − 걸음) ÷ σ − 0.5)`, `σ = MAD ÷ 0.6745`. 마지막 `S > 4`이고, `S`가 0보다 큰 상태가 5일 이상 이어졌고, 최근 7일 중앙값이 기준선의 80% 이하면 `gradual_decline`이다. `change_date`는 그 상태가 시작된 날이다.
7. 나머지는 `stable`이다.

오늘(한국 시간)은 아직 끝나지 않았으므로 판정에 넣지 않는다.

### 4-3. 돌봄 필요도

| 항목 | 계산 | 최대 |
| --- | --- | --- |
| `activity` | 비교 값이 기준선보다 줄어든 비율 ÷ 60% × 40. 비교 값은 급락이면 `change_date`부터의 중앙값, 아니면 최근 7유효일 중앙값 | 40 |
| `stability` | 걸음 시간 변동, 좌우 접지 시간 차이, 뒤꿈치→발볼 시간이 각각 기준선보다 커진 비율 ÷ 50% × (20 ÷ 3) | 20 |
| `welfare_gap` | `virtual_history`에서 `using`이 0개면 30, 1개면 15, 2개 이상이면 0 | 30 |
| `environment` | `weather_alerts`에서 그 지역에 발효 중인 한파·폭염 경보 10, 주의보 6, 없으면 0 | 10 |

- 항목마다 0과 최대 사이로 자르고, 항목을 먼저 반올림한 뒤 더한다. **항목의 합과 전체 점수가 항상 같아야 한다.**
- 안정성의 비교 값은 활동과 같은 기간의 중앙값, 기준선은 같은 규칙의 기준선 재료 기간이다. 계산할 수 없는 지표는 0점으로 두고 `missing`에 이름을 넣는다. 모두 없으면 `stability`를 넣는다. `stride_length`는 항상 `missing`에 있다.
- `level`: 0~59 `low`, 60~79 `watch`, 80~100 `high`. `forming`이면 점수와 단계를 `null`로 둔다.
- 근거 문장은 숫자가 들어간 한국어 한 문장이다. 예: "최근 이틀 걸음이 평소 4,000걸음에서 1,875걸음으로 53% 줄었습니다", "이용 중인 지원을 확인하지 못했습니다(시연용 가상 이력)". 질환, 위험, 낙상이라는 말을 쓰지 않는다.
- `care_scores`에 `trend`와 함께 `change_date`도 저장한다. 추천(`agent`)이 이 값을 읽는다.
- `weights_version`은 `demo-1`. 숫자는 모두 `analysis/config.py`에 둔다.
- 1분마다 다시 계산해도 점수, 판정, `change_date`, 근거가 그대로면 `care_scores`에 새 줄을 넣지 않는다.

### 4-4. 케이스 만들기

`recompute()` 끝에서 다음을 부른다. 케이스를 만드는 규칙은 다른 세션이 맡는다.

| 조건 | 호출 |
| --- | --- |
| `sudden_drop` | `ensure_case(conn, elder_id, "sudden_drop", score_id, event_key=f"sudden_drop:{source}:{change_date}", text="걸음이 이틀 연속 크게 줄었음")` |
| `gradual_decline` | `ensure_case(..., "gradual_decline", score_id, event_key=f"gradual_decline:{source}:{그 달의 첫날}", text="2주 동안 걸음이 조금씩 줄었음")` |
| 위가 아니고 점수 ≥ 60 | `ensure_case(..., "threshold", score_id, event_key=f"threshold:{source}:{오늘 날짜}", text="돌봄 필요도가 기준보다 높음")` |

- 같은 하락이면 `event_key`가 매번 같다. 그래서 매분 불러도 보호자에게 한 번만 묻는다.
- 실측 대상자의 마지막 수신이 10분보다 오래됐으면 부르지 않는다. 기록이 끊긴 것을 걸음이 준 것으로 보지 않기 위해서다. `virtual`은 이 조건을 보지 않는다.

### 4-5. `main_source(conn, elder_id)`

화면에 보여 줄 출처를 정한다. 최근 24시간 안에 `step_cycles`가 있으면 가장 최근 것의 출처, 없으면 `daily_metrics`의 가장 최근 날짜의 출처, 그것도 없고 기기가 있으면 `slipper`, 아니면 `None`.

### 4-6. API (`worker`, `admin`. 모두 `check_elder()`를 거친다)

- `GET /elders/{id}/metrics/daily?from=&to=`: 기본은 최근 28일. 줄이 없는 날도 `no_data`로 채워 날짜가 끊기지 않게 한다. 오늘은 기록이 있을 때만 넣는다. `baseline: {steps, status, metrics: {...}}`, `change_date`를 붙인다.
- `GET /elders/{id}/metrics/hourly?date=`: 24개. `minute_stats`가 없는 시간은 `steps: null`. `virtual`이면 모두 `null`이다. 시간대별 값을 지어내지 않는다. 기본 날짜는 기록이 있는 마지막 날.
- `GET /elders/{id}/score`: 최신 `care_scores`. 없으면 `score: null`, `components: []`.

### 4-7. 주기 작업

1분마다 최근 10분 안에 기록을 받은 대상자의 오늘 값을 다시 계산한다. 날짜가 바뀌면 어제 값을 한 번 더 계산해 판정에 넣는다.

## 5. 시험 (`tests/test_metrics.py`)

한 주를 `[3400, 3600, 3800, 4000, 4200, 4400, 4600]`이라 하고, 네 번 반복한 28일을 '평소'라 한다.

| 입력 | 기대 |
| --- | --- |
| 평소 | `stable` |
| 평소 + 1900 | `stable` (하루로는 판정하지 않음) |
| 평소 + 1900, 1850 | `sudden_drop`, 변화일은 첫째 날. 중앙값 4000, MAD 400, z는 −3.54와 −3.63 |
| 위에 1500을 12일 더 | 계속 `sudden_drop`, 변화일 그대로, 기준선 4000 그대로 |
| 평소 + 1900, 4000 | `stable` |
| 평소 + 1900, 1850, 4100, 4200 | `stable` |
| `4000,4200,3800,4100,3900,4300,3700`을 두 번 + 14일 동안 매일 평소의 4%씩 줄어듦 | `gradual_decline`. `sudden_drop`이 아님 |
| 유효일 4일 | `forming`, 점수 `null` |
| 중간에 기록 없는 날 5일 | 그날을 건너뛰고 판정. 기록 없는 날은 `null` |

그 밖에

1. `평소 + 1900, 1850`을 `virtual`로 넣고 가상 이력이 `unknown` 하나면 활동 35점, 복지 공백 30점이다. 좌우 접지 차이 3.2→4.8, 걸음 시간 변동 3.1→3.9, 뒤꿈치→발볼 118→130이면 안정성 11점, 합 76점 `watch`다.
2. 항목의 합이 전체 점수와 같다. 무작위 자료 200개로 확인한다.
3. 같은 급락으로 `recompute()`를 열 번 불러도 `ensure_case`에 넘긴 `event_key`가 모두 같다.
4. 왼발만 기록한 날 `stance_diff_pct`가 `null`이고 이유가 `one_side`다.
5. 23시 59분과 0시 0분의 기록이 서로 다른 날에 들어간다.
6. 시간대별 합이 그날 걸음 수와 같다.
7. 수신이 끊긴 실측 대상자에게는 `ensure_case`를 부르지 않는다.

실행: `cd server && python -m pytest -q`. 기대값이 맞지 않으면 시험을 고치지 말고 어느 규칙에서 달라지는지 알린다.

## 6. 하지 말 것

- 케이스 만들기 규칙, 히트맵, 재생, 화면을 만들지 않는다.
- 새 패키지를 넣지 않는다. 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.

## 7. 끝나면 보고할 것

시험의 실제 출력, 바꾼 파일, 직접 정한 것과 이유, 확인하지 못한 것.
