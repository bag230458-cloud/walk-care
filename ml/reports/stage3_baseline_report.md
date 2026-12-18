# 3단계 개인별 보행 기준선·활동 변화 분석 및 FSR402 포화 처리 보고 (2026-12-18)

## 1. 기존 구현과 실행프롬프트 3단계 비교

- 기존 `app/activity.py`는 실행프롬프트 3단계의 걸음 수 규칙을 이미 구현하고 있었다: 직전 최대 28개 유효일 중앙값 `m`·MAD·표본 σ, 5일 미만 형성 중, MAD/σ=0 보류, `Z=0.6745(x-m)/MAD`, `d=(m-x)/σ-0.5`, `S=max(0,이전S+d)`, Z≤-3.5 2일 급락, d>0 2일+ S>4 누적 하락, 첫 신호일 관찰만, 기준선 동결/회복 시 보류값 반영·경보 구간 제외·회복일 1회, 결측 2일 기기 확인, 0걸음 유효, 중복 날짜 첫 값 유지.
- 유지한 것: 위 걸음 수 알고리즘과 기존 `activity_status`(형성 중·판정 보류·평소 범위·하락 관찰·안부 확인), 기존 A~G 시험.
- 확장한 것: 다지표 개인 기준선(`app/baseline.py`), 8종 결과 상태 라벨(`result_status`), 7/28일 추세, 보행 안정성 준비, 실시간 센서→KST 일별 집계, 신규 API, FSR402 ADC 0~4095/포화 추적.
- 기존 학습 모델(CNN-LSTM 활성)과 2D 학습·검증 산출물은 변경·재학습하지 않았고 웹 프론트엔드 파일도 수정하지 않았다.

## 2. 기기 등록 버그 수정

- 문제: `app/service.py`의 `get_engine_result()`와 `_series_observation_rows()`가 `device_pairs WHERE participant_id=? ORDER BY id LIMIT 1`로 기기를 선택했다. B에 `ARD-PAIR-B`·`AAA-PAIR-B`처럼 `DEMO-PAIR-B`보다 사전순 앞선 기기 쌍을 등록하면 기존 가상 30일 시리즈 대신 실시간 기기 쌍을 조회해 일별 데이터가 사라졌다.
- 수정: 가상 시리즈를 `participant_id`, 고정 `device_pair_id="DEMO-PAIR-{id}"`, `observation_scope="daily_steps_kst_0000_2400"`, `source="virtual_demo_30d"`로 명시 조회한다. 실시간 기기 등록과 가상 시리즈를 완전히 분리했다.
- 회귀 검증: `AAA-PAIR-B`, `ARD-PAIR-B` 새 기기 쌍 등록 후 대시보드 B `today.steps=1550`, timeline 30일, `get_engine_result` 30 item·최신 1550, 기준선 API 최신 1550·`안부 확인 필요` 유지 확인.

## 3. 개인별 다지표 기준선

`app/baseline.py`가 각 지표별로 직전 최대 28개 유효 관측일의 중앙값·MAD·표본표준편차·변화율·Modified Z를 계산한다. 값이 없으면 0이 아니라 `unconfirmed`/`null`로 둔다.

| 지표 키 | 의미 | 단위 |
|---|---|---|
| `steps` | 일일 걸음 수 | 걸음/일 |
| `activity_time_sec` | 일일 활동(유효 착용 관찰) 시간 | 초/일 |
| `stationary_time_sec` | 일일 정지 시간 | 초/일 |
| `step_interval_mean_ms`, `step_interval_cv` | **양발 번갈아** 접촉 걸음 간격 평균·변동계수 | ms, 비율 |
| `same_foot_step_interval_mean_ms`, `same_foot_step_interval_cv` | **같은 발** 연속 접촉 간격 평균·변동계수(별도 지표) | ms, 비율 |
| `contact_time_left_mean_ms`, `contact_time_right_mean_ms` | 좌우 평균 접지 시간 | ms |
| `contact_time_asymmetry_pct` | 좌우 접지 시간 비대칭 | % |
| `heel_to_ball_mean_ms` | 뒤꿈치→발볼 접촉 시점 차이 | ms |
| `activity_by_hour` | 시간대별 활동량(24시간) | 걸음/시간 |

- 각 지표 기준선에 `valid_observation_count`, `median`, `mad`, `sigma`, `latest`, `change_pct`, `decrease_rate_pct`, `modified_z`, `status`(`ready/forming/unconfirmed/no_current/zero_spread`), `measurement_quality`, `last_valid_date`를 함께 제공한다.
- 기존 걸음 수 판정은 `activity.py`의 동결 기준선 `m`과 `activity_signal`을 그대로 사용하며, 기준선 API에는 `activity_baseline_m`과 지표별 rolling 기준선을 함께 노출한다.
- 결과 상태: `기준선 형성 중`, `평소 범위`, `활동량 하락 관찰`, `급격한 활동량 감소`(rapid만), `점진적인 활동량 감소`(cumulative만), `안부 확인 필요`(혼합/확인), `데이터 부족`, `기기 확인 필요`. `decline_pattern`은 `rapid_drop`, `cumulative_decline`, `mixed`로 구분한다.
- 같은 1550걸음 시험: A(평소 1550)는 `평소 범위`, B(평소 4000)는 `안부 확인 필요`·감소율 61.25%·S 10.91로 서로 다른 결과를 확인했다.

## 4. 보행 안정성 준비

- 지표: 걸음 간격 변동성(`step_interval_cv`), 같은 발 간격 변동성, 좌우 접지 시간 비대칭, 뒤꿈치→발볼 이동 시간, 좌우 접지 시간 변화, 양발 번갈아 간격. 개인별 중앙값·MAD·σ·평소 범위(중앙값±2MAD)·현재값·변화율·Modified Z를 계산한다.
- 임계값 분리: 가상·합성은 `demo_thresholds_unvalidated`(시연용 Z±2.0 또는 변화±25%)로 `change_watch_demo`/`within_usual_range_demo`; 실측 `arduino_realtime`은 `real_thresholds_unconfirmed`로 `value_only_threshold_unconfirmed`이며 `thresholds_applied=null`이다. 보행 지표만으로 질환·낙상 위험을 확정하지 않는다.

## 5. 실시간 데이터 → KST 일별 활동 기록

- `sensor_session_daily` 테이블을 추가하고, 세션 증분 상태의 KST 날짜별 집계(걸음·유효/불충분/정지 시간·보행 특징 누적·시간대별 활동·원시 압력 통계)를 세션·날짜 단위로 저장한다.
- 조회 시 같은 참여자·기기 쌍·출처·관찰 범위·날짜의 여러 세션을 합산한다. 중복 패킷은 세션 증분 상태에서 제외되어 중복 집계되지 않으며, 서버 재시작 후 저장 상태로 이어진다. KST 자정 경계는 1초 창 시작 시각을 UTC+9 날짜로 귀속해 분할한다.
- 출처 `virtual_demo_30d`, `sensor_simulator`, `arduino_realtime`, `simul_public_replay`는 완전히 분리한다. 공개 재생은 압력·걸음이 없어 일별 판정에서 제외한다.
- 유효 기준은 환경변수 `WALKCARE_DAILY_MIN_VALID_SECONDS`, `WALKCARE_DAILY_MIN_OBSERVED_SPAN_SECONDS`, `WALKCARE_DAILY_MIN_COVERAGE_RATIO`, `WALKCARE_DAILY_OBSERVE_START_HOUR/END_HOUR`로 설정한다. 기본 미설정 실측은 `insufficient`/`daily_validity_threshold_unconfigured`, `steps=null`이며 짧은 세션을 24시간치로 환산하지 않는다. 테스트에서만 합성 기준을 명시해 다중 세션 합산·자정 분할·재시작·실제 0걸음을 검증했다.

## 6. 신규 백엔드 API (역할 권한 유지)

- `GET /api/participants/{id}/baseline` — 최신 판정, 다지표 기준선, 시간대 기준선, 7/28일 추세, 관측 상태
- `GET /api/participants/{id}/daily` — KST 일별 활동·품질·보행 특징·세션 수
- `GET /api/participants/{id}/trends` — 최근 7일·28일 활동량 추세·평소 대비 변화율
- `GET /api/participants/{id}/gait-stability` — 보행 안정성 지표·평소 범위·변화량
- `GET /api/participants/{id}/anomalies` — 이상 탐지 결과·신호 목록·기기 결측 이벤트·이력
- `GET /api/participants/{id}/observation-status` — 관측 품질·수집/기기 상태·유효 기준
- 공통 Query: `source`, `device_pair_id`, `observation_scope`, `through_date`, `start_date`, `end_date`, `share_token`. 복지사 담당/어르신 본인/보호자 활성 공유만 허용한다. 상세 필드·단위·결측 처리는 `API_SPEC.md` 10절.

## 7. FSR402 2kgf·12bit ADC 포화 처리

- 하드웨어 확인: FSR402 상한 약 2kgf, ESP32-C3 12bit ADC 0~4095. `pressure_mode="adc"`의 heel/ball은 0~4095만 유효(0·4095 포함), 음수/4096 이상은 400. `normalized` 입력은 재변환하지 않으며 kgf/체중 환산(`ADC/4095×2kg`)을 하지 않는다.
- `app/pressure_quality.py`가 4센서를 독립 추적: 원시 ADC 최소/최대/마지막, 상대 접촉 강도, 상한·하한 도달 플래그/횟수, 보정 기준 방향(`increasing`/`decreasing`/`unknown`), 포화 횟수·비율, 현재/최대 연속 포화 시간, `saturation_quality`, `contact_timing_reliable`, `raw_stats`(overall/unloaded/light/loaded/walking의 count·min·max·mean·std·근사 백분위).
- 단발성 포화는 `brief_saturation`으로 고장·규칙 중단으로 보지 않는다. 최대 연속 ≥1000ms 또는 비율 ≥10%는 `saturation_suspected`(시연·검증용 잠정 기준)로 해당 발의 접촉·해제 시점 신뢰 불가 → 해당 발 걸음 수·접지 시간·같은 발 간격·뒤꿈치→발볼 및 교차 지표(비대칭·양발 번갈아 간격) `null`, `rule_available=false`, `quality=insufficient`, `model_rule.comparison="unavailable"`.
- 압력 포화와 무관하게 IMU 12채널 CNN-LSTM은 기존 조건으로 계속 추론하며, 규칙 비교 불가는 모델 불일치로 처리하지 않는다.
- 시험: ADC 0/4095 유효, 4096/-1 등 거절, 정상 증가·감소 방향, 원시값 분포, 보행 중 순간 포화, 장시간 포화(왼발 뒤꿈치), 한쪽 발·발볼만 포화, 감소 방향 0 레일 포화, IMU 정상 추론·모델-규칙 비교 불가, 미착용 vs 실제 정지 구분.

## 8. 테스트·그래프·변경 파일

- 전체 자동 테스트: `.venv/bin/python -m pytest -q` → **103 passed** (기존 88 + `tests/test_3_stage3_extensions.py` 7 + `tests/test_3_pressure_saturation.py` 8).
- 가상 시나리오 그래프(`ml/experiments/stage3/make_stage3_figures.py`, `stage3_scenarios.json`; 모든 그래프에 “가상 시연 자료 (VIRTUAL DEMO DATA ONLY)” 명시):
  - `ml/figures/stage3/01_personal_30day_activity_baseline.png`
  - `ml/figures/stage3/02_same_steps_different_baseline.png`
  - `ml/figures/stage3/03_modified_z_changes.png`
  - `ml/figures/stage3/04_cusum_s_changes.png`
  - `ml/figures/stage3/05_rapid_vs_gradual_decline.png`
  - `ml/figures/stage3/06_missing_vs_actual_activity.png`
- 주요 변경: `app/service.py`, `app/baseline.py`(신규), `app/pressure_quality.py`(신규), `app/gait_features.py`, `app/sensor_incremental.py`, `app/calibration.py`, `app/realtime.py`, `app/slipper.py`, `app/database.py`, `app/server.py`, `tests/test_3_stage3_extensions.py`(신규), `tests/test_3_pressure_saturation.py`(신규), `tests/test_2f_prep.py`(같은 발/양발 간격 구분 assertion), `API_SPEC.md`, `ARDUINO_INTEGRATION.md`, `CONTRACT.md`, `PROGRESS.md`, `HANDOFF.md`.
- 미실시·미검증: 실제 FSR402 2kgf/ADC1 분포·포화 실측, ADS/감쇠·배선, 보행 안정성 실측 임계값 확정, 실기기 성능. PMData, 최종 돌봄 필요도 점수, 외부 공공데이터 API는 이후 단계.
