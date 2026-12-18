# 보행 균형·안정성 독립 특징 분석 보고서

## 1. 범위와 원칙

- 기존 모델·백엔드·프론트엔드·DB·`app/` 코드를 수정하지 않고 `ml/experiments/balance_stability/` 안에 독립 분석 모듈을 구현했다.
- 절대 압력(kgf)이나 하중 비율 대신 **접촉/해제 시점, 접촉 지속시간, 접촉 간격, 임계값 민감도**를 사용한다. 자이로는 저회전 구간과 접촉 시점 정렬을 탐색적으로 계산한다.
- 현재 오른발 실측 데이터는 1인·1세션·오른발만 있고 독립 정답이 없다. 따라서 아래 수치는 **성능(정확도/F1 등)이 아니라 탐색적 기술통계**이며, 모든 지표는 품질 게이트를 통과하지 못해 `limited`/`unavailable`/`blocked`로 분류되고 RAG 근거에서 제외된다.
- 입력·출력·계산은 `balance_features.py`에, 실측 실행은 `run_balance_analysis.py`에 분리했다. 결과 파일은 `outputs/right_foot_balance_analysis.json`(전체)과 `outputs/right_foot_balance_summary.json`(요약)이다.

## 2. 구현 내용

### 2.1 압력 접촉 이벤트 (`detect_contact_events`)

- ADC 상승 시 `contact_high_adc`(기본 2048) 이상에서 접촉 시작, 하강 시 `contact_low_adc`(기본 1024) 이하에서 해제하는 히스테리시스 상태를 사용한다.
- 지속시간이 `contact_min_ms`(기본 60ms) 미만인 짧은 펄스는 이벤트에서 제외한다.
- 기록 시작 시 이미 접촉 상태인 이벤트는 `contact_count_all`/`contact_ratio`에는 포함하지만, 걸음 간격·지속시간 같은 보행 이벤트 통계에서는 제외한다(`started_at_recording_start`). 기록 종료 시 열린 접촉은 `open_contact_at_end`로 표시한다.
- 비유한 압력값은 접촉/해제 이벤트를 만들지 않고 `nonfinite_values_*` 사유로 품질을 제한한다. 시간 간격이 `max_time_gap_ms`(기본 1000ms)를 넘으면 `time_gaps_*` 사유로 품질을 제한한다.
- 임계값 민감도는 high 비율 0.35/0.50/0.65 조합에서 접촉 이벤트 수를 다시 계산해 변동 폭을 확인한다. 이벤트 수 변동이 작아도 보정·검증 조건을 통과하지 못하면 `valid`가 되지 않는다.
- 접촉 상태의 자기상관으로 반복 주기 후보(`periodicity_autocorr`)를 탐색적으로 계산한다.

### 2.2 발뒤꿈치-발볼 접촉 시작 간격 (`_pair_heel_ball`)

- 같은 발에서 heel 접촉 시작 후 `heel_ball_max_pair_ms`(기본 1초) 이내에 시작하는 첫 ball 접촉을 1:1로 매칭한다.
- 두 채널이 모두 `valid`이고 쌍이 있을 때만 `valid`/RAG 가능으로 둔다. 한 채널이라도 `limited`면 `limited`, 쌍이 없으면 `unavailable`이다.
- 이는 하중 이동 시간(heel-to-ball transition)의 임상 지표가 아니라 접촉 시작 시점 차이의 탐색적 대리값이다.

### 2.3 자이로 (`_analyze_gyro`)

- 자이로 크기(`norm`)가 `gyro_rest_threshold_rad_s`(기본 0.20 rad/s) 미만인 구간을 `gyro_rest_gap_merge_ms`(기본 200ms) 이하의 짧은 비저회전 간격을 합쳐 찾고, `gyro_rest_min_ms`(기본 1000ms) 이상일 때 저회전 구간(`stop_periods`)으로 기록한다. 이는 독립 관찰로 검증된 '정지'가 아니라 **저회전 휴지 후보**다.
- heel 접촉 시작 ±`gyro_contact_window_ms`(기본 200ms) 구간의 최대 자이로 크기가 `gyro_activity_threshold_rad_s`(기본 0.50 rad/s) 이상이면 접촉-자이로 정렬로 센다. 정확도 라벨이 아니라 탐색적 정렬률이다.
- 기본 설정은 `gyro`(원본)와 `gyro_bias_corrected`가 모두 있으면 `gyro_bias_corrected`를 사용하고 `input_source`에 남긴다. 이 모듈은 추가 bias 보정을 하지 않는다.
- 자이로 보정·축 보정·저회전 임계값·활동 임계값 검증 플래그가 모두 참이고 비유한 값·시간 gap이 없을 때만 자이로 활동/휴지 통계가 `valid`가 된다. 접촉-자이로 정렬은 추가로 heel 접촉 품질과 자이로 품질이 모두 `valid`여야 한다.

### 2.4 양발 균형 (`_bilateral_analysis`)

- left·right 모두 존재하고 각각 heel 접촉 이벤트가 있을 때만 계산한다. 한쪽이라도 없으면 모든 좌우 지표를 `null`로 두고 사유를 남긴다.
- 계산 항목: 좌우 heel 접촉 지속시간 평균 차이(ms, %), 좌우 각각의 heel 접촉 간격, 좌우 접촉 시작을 시간순으로 합쳤을 때 서로 다른 발이 연속된 교대 간격과 CV, heel 접촉 상태 기반 이중지지/왼발 단일지지/오른발 단일지지 비율, 좌우 자이로 크기 평균 비율.
- 양발 모두 heel 품질 `valid`, 각 heel 이벤트 ≥3, 압력 보정·임계값 검증 완료, 양발 자이로 품질 `valid`일 때만 `valid`가 된다.
- 압력 상태 기반 이중지지/단일지지 비율과 좌우 차이는 FSR 위치·포화·보정에 민감하므로 임상 균형 지표로 검증되지 않았다.

### 2.5 품질 게이트와 RAG 제외

| 지표 그룹 | `valid` 조건 | 현재 상태 |
|---|---|---|
| `{side}_heel_contact_timing`, `{side}_ball_contact_timing` | 압력 보정 확인 + 임계값 검증 + 접촉 이벤트 ≥3 + 포화율 ≤0.10 + 임계값 민감도 low + 비유한 값 없음 + 시간 gap 없음 | 오른발 heel/ball 모두 `limited` |
| `{side}_gyro_activity_rest` | 자이로 보정·축 보정·저회전/활동 임계값 검증 + 비유한 값 없음 + 시간 gap 없음 | 오른발 `limited` |
| `{side}_gyro_pressure_alignment` | 위 자이로 `valid` + heel 접촉 `valid` | 오른발 `limited` |
| `{side}_heel_ball_onset_timing` | heel·ball 접촉 모두 `valid` + 쌍 존재 | 오른발 `limited` |
| `bilateral_heel_contact_balance` | 양발 heel `valid` + 양발 이벤트 ≥3 + 압력 보정/검증 + 양발 자이로 `valid` | 왼발 없음 → `unavailable` |
| `pressure_load_distribution` | 힘 보정(ADC→하중) 및 하중 매핑 + 비포화·검증 | 힘 보정 없음·포화 → `blocked` |

- `rag_evidence.rag_eligible_metric_groups`에는 `rag_eligible=true`인 그룹만 들어간다. `limited`/`unavailable`/`blocked`는 `excluded`에 사유와 함께 들어가며, 절대 위기 판단·복지 추천의 근거로 쓰지 않는다.
- `pressure_load`는 현재 ADC를 kgf/하중으로 바꾸는 힘 보정이 없으므로 검증 플래그를 모두 켜도 하중 비율을 계산하지 않고 항상 차단한다.

## 3. 현재 오른발 실측 데이터 결과

입력: `ml/experiments/right_foot/outputs/actual_processed.npz` — 3,450샘플, 68.98초, 시간 gap 0, 왼발 없음, 오른발 자이로는 `gyro_bias_corrected_rad_s` 사용. 모든 설정은 기본값(보정·검증 플래그 `false`)이다.

### 3.1 압력 접촉 특징

| 항목 | 오른발 heel | 오른발 ball |
|---|---:|---:|
| 포화(ADC 4095) 비율 | 0.4664 | 0.7455 |
| 접촉 상태 비율 | 0.4870 | 0.9699 |
| 전체 접촉 이벤트 수 | 59 (시작 시 진행 중 1 포함) | 23 (시작 시 진행 중 1 포함) |
| 보행 접촉 이벤트 수 | 58 | 22 |
| 접촉 지속시간 중앙값 / 평균 (ms) | 210 / 340.7 | 1,070 / 2,245.5 |
| 접촉 지속시간 범위 (ms) | 60 ~ 1,700 | 360 ~ 12,280 |
| 접촉 간격 중앙값 / 평균 (ms) | 920 / 953.3 | 1,220 / 2,399.0 |
| 임계값 민감도 이벤트 범위 | 57 ~ 58 (`low`) | 22 ~ 22 (`low`) |
| 자기상관 피크 (ms, 상관) | 1,680, 0.434 | 640, 0.168 |
| 품질 | `limited` | `limited` |
| RAG 가능 | `false` | `false` |

- heel은 임계값을 바꿔도 이벤트 수가 57~58로 유지됐고, 접촉 지속시간·간격은 걸음 주기와 유사한 범위를 보였다. 그러나 포화 46.6%, 보정·임계값 미검증, 독립 정답 없음 때문에 **탐색적 후보**일 뿐이다.
- ball은 접촉 상태 비율이 97.0%이고 일부 접촉 지속시간이 12.28초에 달한다. 발볼이 실제로 계속 닿아 있었다기보다 포화·임계값/히스테리시스 상태가 해제되지 않았을 가능성이 높다. 따라서 ball 접촉 이벤트 수가 임계값에 안정적이라는 사실만으로 ball 접촉 시점을 신뢰할 수는 없다.

### 3.2 heel-ball 접촉 시작 쌍

- 18쌍이 검출됐고 시작 시점 차이는 평균 333.3ms, 중앙값 140ms, 범위 60~940ms, CV 0.95였다.
- ball 채널이 기록 대부분에서 접촉 상태로 유지되고 두 채널 모두 `limited`이므로 이 값은 **heel-to-ball 전환 시간으로 해석하지 않는다**. 품질 `limited`, RAG 제외.

### 3.3 자이로 활동·저회전 후보·접촉 정렬

- bias-corrected 자이로 크기: 평균 0.7487 rad/s, 중앙값 0.0785, p95 3.2288, 최대 7.2835.
- 고활동(≥0.50 rad/s) 비율 33.5%, 저회전(<0.20 rad/s) 비율 61.7%.
- 저회전 후보 구간 4개: 지속시간 15.04초(기록 시작 포함), 1.06초, 8.00초, 1.14초. 임계값·보정 미검증, 독립 정지 라벨 없음으로 품질 `limited`.
- heel 접촉 58개 중 ±200ms 구간 최대 자이로가 0.50 rad/s 이상인 경우는 39개(67.2%)였다. 이는 정렬률이지 민감도/정확도가 아니며, heel 품질과 자이로 품질이 모두 `valid`가 아니므로 품질 `limited`.

### 3.4 양발·하중

- `bilateral`: `available=false`, `reason=left_foot_data_missing`, `quality=unavailable`. 좌우 접촉시간 차이·교대 간격·이중지지 비율·자이로 비율 모두 `null`.
- `pressure_load`: `available=false`, `quality=blocked`. 힘 보정·하중 매핑이 없고 오른발 heel 46.6%, ball 74.6% 포화이므로 좌/우 하중 비율을 계산하지 않는다.

### 3.5 RAG 근거

`rag_eligible_metric_groups`는 **빈 배열**이다. 제외된 8개 그룹과 상태:

| 그룹 | 상태 | 핵심 사유 |
|---|---|---|
| `left_foot` | `unavailable` | `left_foot_data_missing` |
| `right_heel_contact_timing` | `limited` | 보정·임계값 미검증, 포화 0.466 > 0.10 |
| `right_ball_contact_timing` | `limited` | 보정·임계값 미검증, 포화 0.746 > 0.10 |
| `right_gyro_activity_rest` | `limited` | 자이로 보정·축·임계값 미검증 |
| `right_gyro_pressure_alignment` | `limited` | heel 접촉·자이로 품질 미달 |
| `right_heel_ball_onset_timing` | `limited` | heel·ball 접촉 품질 미달 |
| `bilateral_heel_contact_balance` | `unavailable` | `left_foot_data_missing` |
| `pressure_load_distribution` | `blocked` | 힘 보정 없음, 포화·보정 미검증 |

## 4. 검증

- `ml/experiments/balance_stability/tests/test_balance_features.py`에 7개 테스트를 추가했다.
  - 히스테리시스·최소 지속시간·초기 접촉 제외
  - 합성 유효 데이터에서 품질 `valid`/RAG 허용 및 heel-ball 이벤트 페어링 회귀 방지
  - 포화/이벤트 부족 시 RAG 제외
  - 시간 gap 품질 제한
  - 자이로 저회전 구간·접촉 정렬·비유한 값 게이트
  - 합성 양발 데이터의 좌우 비대칭·교대 간격·이중지지 계산, 왼발 누락 시 null 처리
  - 실제 오른발 요약에서 RAG 허용 그룹이 비어 있고 모든 미검증 지표가 제외되는지 확인
- 실행 결과: `10 passed` (기존 `test_balance_stability.py` 3개 + 신규 7개). 합성 데이터 테스트는 알고리즘의 수식적 동작을 확인하는 것이며 실제 센서 정확도를 입증하지 않는다.

## 5. 한계

- 실제 데이터는 오른발만 있고 독립 접촉/보행/정지 정답이 없어 접촉 이벤트 정확도, 보행 주기 정확도, 양발 균형 타당도를 평가할 수 없다.
- FSR 포화가 심하고 힘 보정이 없어 하중·하중 비율·포화 상태의 실제 접촉 해제를 신뢰할 수 없다. ball 채널의 97% 접촉 상태는 특히 주의가 필요하다.
- 자이로 축·장착 방향·bias 보정 상태가 독립 검증되지 않아 회전각·턴·좌우 회전 비대칭을 계산하지 않는다.
- 임상·낙상 위험·균형 이상 판정은 하지 않는다. 어떤 수치도 위기/RAG 근거로 사용하지 않는다.

## 6. 재현과 산출물

```bash
.venv/bin/python ml/experiments/balance_stability/run_balance_analysis.py
.venv/bin/python -m pytest -q ml/experiments/balance_stability/tests
```

- `ml/experiments/balance_stability/balance_features.py`: 독립 특징 추출·품질 게이트·RAG 근거 생성
- `ml/experiments/balance_stability/run_balance_analysis.py`: 오른발 실측 실행기
- `ml/experiments/balance_stability/outputs/right_foot_balance_analysis.json`: 전체 분석 결과
- `ml/experiments/balance_stability/outputs/right_foot_balance_summary.json`: 요약 결과
- `ml/experiments/balance_stability/tests/test_balance_features.py`: 신규 테스트
- `ml/experiments/balance_stability/DATA_COLLECTION_PLAN.md`: 검증용 실측 수집 계획

기존 `REPORT.md`, `datasets_survey.md`, `analyze_right_foot.py`, 기존 `outputs/` 3개 파일과 다른 프로젝트 코드는 수정하지 않았다.
