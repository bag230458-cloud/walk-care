# 보행 균형·안정성 분석 검증 업데이트 보고서 (v3)

기존 v2 산출물은 `ml/experiments/balance_stability/outputs/before_validation/`에 스냅샷으로 보존했다. 이 문서는 ① 검증 중 발견된 문제의 수정, ② 수정 전후 비교, ③ 실제 데이터 재분석 결과, ④ 좌/우 CSV 자동 분석·한글 시각화, ⑤ 회귀 테스트 결과를 정리한다.

## 1. 수정 요약

| 발견된 문제 | 수정 내용 | 검증 |
|---|---|---|
| 기존 heel-ball 18쌍 중 4쌍이 다음 heel 접촉 이후 ball을 연결 | 같은 보행 주기(다음 heel 접촉 시작 전)에 시작한 ball만 1:1 쌍으로 인정. 기존 교차주기 4쌍은 제거하고, 해당 ball이 같은 주기의 올바른 heel에 속하면 그 heel과 재연결 | 합성 회귀 테스트 + 실제 데이터 레거시 비교 |
| 0.5초 누락 시 실제 300ms 접촉이 600ms로 계산되고 정상 근거로 인정될 수 있음 | 샘플 간격 기준(50Hz 약 30ms 초과)으로 gap을 검출. gap/비유한 값과 맞닿은 접촉은 이벤트·지속시간에서 제외, gap을 포함한 접촉·보행 간격 제외, 자기상관 보류, support 비율 보류, 세션 `valid`/RAG 차단 | 0.5초 gap 및 NaN 결측 회귀 테스트 |
| 뒤꿈치 접촉만의 지지 비율이 발 전체 접지처럼 오해될 수 있음 | `heel_only_support`와 `observed_sites_support`(heel 또는 ball 두 관측 지점)를 분리하고 basis·한계 문구를 명시. 두 지점으로 발 전체 접지를 관측했다고 주장하지 않음 | 합성 양발 데이터에서 double support 차이 검증 |
| 측정 위치·포화가 결과에 미치는 영향 미검증 | `sensor_design_validation`에 site effect와 포화 샘플 결측 처리 민감도 분석 추가. 진단용으로만 RAG에서 제외 | 실제 오른발 재분석 + 합성 포화 테스트 |
| 실행기가 오른발 NPZ만 입력 | `run_csv_analysis.py` 추가: 좌/우 CSV 동시 입력, timestamp 그리드 동기화, 중복/충돌/역순/결측 점검, 자동 분석, 한글 그래프 5종 생성 | CLI E2E 테스트 |
| 결측·중복 수신 등 신뢰도 저하 시 RAG 오염 가능 | 세션 단위 ingest gate 추가(중복·충돌·역순·동기화 결측 시 세션 전체 RAG 차단). 기존 보정·검증 기본값 `false` 유지 | 세션 gate 회귀 테스트 |

## 2. 수정 전후 비교

### 2.1 heel-ball 쌍

기존 방식은 heel 접촉 후 1초 이내의 첫 ball을 선택하면서 다음 heel 접촉이 먼저 시작했는지 확인하지 않았다. 실제 데이터에서 기존 18쌍 중 **4쌍이 교차주기**였다.

| 기존 교차주기 쌍 (heel → 잘못 연결된 ball) | 다음 heel 접촉 | 수정 후 같은 주기 연결 |
|---|---|---|
| 50,301ms → 51,101ms (지연 800ms) | 51,001ms | 51,001ms → 51,101ms (100ms) |
| 87,021ms → 87,121ms (지연 100ms) | 87,101ms | 87,101ms → 87,121ms (20ms) |
| 92,761ms → 93,541ms (지연 780ms) | 93,101ms | 93,101ms → 93,541ms (440ms) |
| 93,101ms → 94,021ms (지연 920ms) | 93,901ms | 93,901ms → 94,021ms (120ms) |

- 기존: `legacy_pair_count=18`, 그중 교차주기 4쌍, 기존 유효 14쌍.
- 수정 후: 교차주기 4쌍 제거, 같은 주기의 올바른 heel에 **4쌍 재연결**, 유효 쌍 18쌍. 즉 쌍 개수는 18로 같지만 **구성은 완전히 달라졌고, 다음 heel이 먼저 시작하는 쌍은 0개**다.
- 지연 통계 변화: 평균 **333.3ms → 226.7ms**(-106.7ms), 중앙값 **140ms → 120ms**(-20ms), 최소 60ms → 20ms, 최대 940ms → 940ms, CV 0.952 → 1.040.
- 두 채널 모두 여전히 `limited`(보정 미검증, 포화 46.6%/74.6%, ball 접촉 상태 97.0%)이며 RAG 제외.

### 2.2 시간 gap·결측 처리

| 항목 | 수정 전 (v2) | 수정 후 (v3) |
|---|---|---|
| gap 기준 | 1000ms 초과만 gap으로 간주 | `median(dt)+max(5ms, 0.5×median(dt))` 초과(50Hz 약 30ms) |
| 500ms gap이 접촉 중간에 있는 경우 | 지속시간 600ms로 계산될 수 있고, 보정 플래그가 모두 참이면 `valid`/RAG 가능 | gap에 걸친 접촉 이벤트 폐기(`gap_affected_contact_event_count=1`), 지속시간 통계에서 600ms 제거(최대 100ms), gap 포함 간격 제외, 자기상관 보류, `limited`·RAG 제외 |
| NaN 결측이 접촉 중간에 있는 경우 | 상태를 보존해 지속시간이 늘어날 수 있음 | 결측 인접 접촉 폐기, 결측 구간 포함 간격 제외, 자기상관 보류, `limited`·RAG 제외 |
| support 비율 | gap 여부와 무관하게 상태 기반 계산 | gap 또는 압력 결측이 있으면 support 비율 `null` + 사유 |
| heel-ball 쌍 | gap을 확인하지 않음 | 쌍 간격에 gap/결측이 있으면 제외 |

실제 오른발 데이터는 샘플 간격이 19~21ms(중앙값 20ms)로 gap 기준 30ms를 넘는 구간이 없어 `gap_count=0`이며, 기존 접촉 이벤트 수(heel 58, ball 22)는 변하지 않았다.

### 2.3 지지 비율 기준 분리

- 기존에는 `double_support_ratio`, `left_single_support_ratio`, `right_single_support_ratio`가 heel 접촉 상태만으로 계산됐으나 이름에 지지 기준이 드러나지 않았다.
- 수정 후 양발 결과를 다음 4개 블록으로 분리했다.
  - `gait_timing`: heel 접촉 지속시간 좌우 차이, 교대 걸음 간격, 좌/우 걸음 간격
  - `heel_only_support`: **뒤꿈치 접촉 상태만** 사용한 이중지지·단일지지 비율
  - `observed_sites_support`: **heel 또는 ball 두 관측 지점 중 하나 이상 접촉** 기준 비율
  - `gyro_activity_ratio`: 좌우 자이로 활동 비율
- 합성 양발 데이터에서 heel-only 이중지지 비율은 0.0이었지만 두 관측 지점 기준 이중지지 비율은 0보다 컸다. 두 기준이 실제로 다른 값을 낸다는 회귀 테스트를 추가했다.
- `observed_sites_support`도 중족·외측을 포함한 **발 전체 접지면의 실제 비율이 아니다**. 현재 두 지점 센서로 발 전체 접지를 주장하지 않으며 `full_plantar_contact_available=false`로 남긴다.
- 실제 데이터는 왼발이 없어 두 support 블록 모두 `null`·`unavailable`이다.

### 2.4 RAG 품질 게이트

| 항목 | 수정 전 | 수정 후 |
|---|---|---|
| 실제 오른발 RAG 허용 그룹 | 0개 | **0개** |
| RAG 제외 그룹 수 | 8개 | 12개(양발 4개 블록 분리 + 진단용 1개 추가) |
| 세션 ingest gate | 없음(측면별 품질 사유만) | 중복·충돌·역순·동기화 결측 시 **세션 전체 RAG 차단** |
| 지지 비율 | heel-only 값이 일반 이름으로 노출 | heel-only/두 관측 지점 블록별 품질·RAG 플래그 |
| 센서 위치·포화 진단 | 없음 | `diagnostic_only`, RAG 제외 |

실제 데이터의 RAG 제외 그룹은 `left_foot`, `right_heel_contact_timing`, `right_ball_contact_timing`, `right_gyro_activity_rest`, `right_gyro_pressure_alignment`, `right_heel_ball_onset_timing`, `bilateral_heel_gait_timing`, `bilateral_heel_only_support`, `bilateral_observed_sites_support`, `bilateral_gyro_activity_ratio`, `pressure_load_distribution`, `sensor_site_saturation_diagnostics`이다.

## 3. 실제 오른발 재분석 결과

입력: `ml/experiments/right_foot/outputs/actual_processed.npz` — 3,450샘플, 68.98초, 오른발만, gap 0(기준 30ms), 자이로는 `gyro_bias_corrected` 사용, 보정·검증 플래그 기본 `false`.

| 항목 | 오른발 heel | 오른발 ball |
|---|---:|---:|
| 포화(ADC 4095) 비율 | 0.4664 | 0.7455 |
| 접촉 상태 비율 | 0.4870 | 0.9699 |
| 보행 접촉 이벤트 수(초기 접촉 제외) | 58 | 22 |
| gap/결측으로 폐기된 이벤트 수 | 0 | 0 |
| 접촉 지속시간 중앙값 / 평균 (ms) | 210 / 340.7 | 1,070 / 2,245.5 |
| 접촉 시작 간격 중앙값 / 평균 (ms) | 920 / 953.3 | 1,220 / 2,399.0 |
| 품질 | `limited` | `limited` |
| RAG 가능 | `false` | `false` |

- 교정된 heel-ball 쌍: 18쌍, 시작 지연 평균 226.7ms·중앙값 120ms(범위 20~940ms), 품질 `limited`·RAG 제외.
- 자이로: bias-corrected 크기 평균 0.7487 rad/s, p95 3.2288, 고활동 비율 33.5%, 저회전 비율 61.7%, 저회전 후보 4구간(15.04초, 1.06초, 8.00초, 1.14초). heel 접촉 58개 중 ±200ms 내 활동 기준 충족 39개(67.2%). 모두 `limited`·RAG 제외.
- 양발: 왼발 없음 → 4개 양발 블록 모두 `unavailable`·`null`.
- 하중 비율: 힘 보정 없음 + 포화 → `blocked`.

## 4. 센서 측정 위치·포화 영향 검증

### 4.1 측정 위치 영향 (오른발)

| 지표 | 값 |
|---|---:|
| heel 접촉 상태 비율 | 48.70% |
| ball 접촉 상태 비율 | 96.99% |
| heel과 ball 동시 접촉 비율 | 47.28% |
| heel 또는 ball 접촉 비율 | 98.41% |
| heel만 접촉 | 1.42% |
| ball만 접촉 | 49.71% |
| 둘 다 비접촉 | 1.59% |
| heel − ball 접촉 비율 차이 | **-48.29%p** |

같은 발에서도 측정 위치에 따라 접촉 비율이 48.7%p 차이 났고, ball 채널은 기록의 97.0%에서 접촉 상태로 유지됐다. 이는 지지 비율·접촉 지속시간·heel-ball 전환 해석이 센서 위치와 채널 상태에 크게 의존함을 보여준다. 두 지점 모두 포화가 심해 실제 하중 분포로 해석할 수 없다.

### 4.2 포화 민감도 (포화 샘플을 결측 처리해 재분석)

| 채널 | 원본 유효 이벤트 | 포화 결측 처리 후 이벤트 | 원본 지속시간 중앙값/평균 | 결측 처리 후 중앙값/평균 | 결측 처리 후 품질 |
|---|---:|---:|---:|---:|---|
| heel | 58 | **0** (비유한 영향 45구간) | 210 / 340.7ms | 산출 불가(0개) | `unavailable` |
| ball | 22 | **7** | 1,070 / 2,245.5ms | 500 / 497.1ms | `limited` |

포화 샘플만 결측 처리하면 heel은 유효 접촉이 0개가 되고 ball은 이벤트 수·지속시간이 크게 바뀐다. 현재 접촉 수치가 포화의 영향을 강하게 받는다는 근거이며, 두 채널 모두 RAG에서 제외하는 기존 기준을 유지·강화했다.

## 5. 좌/우 CSV 자동 분석 파이프라인

- 실행 파일: `ml/experiments/balance_stability/run_csv_analysis.py`
- 지원 입력: 좌/우 각 CSV. 현재 펌웨어 형식 `t_ms,ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball`; `#` 주석·UTF-8 BOM 허용. `t_ms`/`fsr_heel`/`fsr_ball` 별칭 및 자이로 없는 압력 전용 CSV도 지원.
- 자이로 단위: `--gyro-units auto|raw_lsb_8g_500dps|rad_s`. plain `gx,gy,gz`는 현재 펌웨어 파이프라인과 동일하게 raw LSB로 간주하며 이 가정을 QC에 기록한다.
- 중복 수신: 동일 timestamp·동일 값은 1개로 병합, 값이 다르면 임의 선택하지 않고 해당 시점 센서값을 NaN 처리하고 충돌로 기록.
- 역순 수신: timestamp로 정렬하고 역순 행 수를 기록.
- 동기화: 행 번호가 아니라 timestamp를 사용. 명시적 `--left-offset-ms`/`--right-offset-ms`만 적용하고, 공통 구간을 `median(dt)` 그리드로 정렬한다. 각 그리드 시점 ±tolerance(기본 0.4×grid step) 내 실제 샘플이 있을 때만 배치하고, 없으면 NaN으로 남긴다(보간·0 채움·복제 없음).
- 세션 ingest gate: 중복·충돌·역순·시간 동기화 결측·비정상 timestamp가 하나라도 있으면 `ingest_qc.rag_gate.passed=false`로 기록하고 **세션 전체 지표를 `valid`/RAG에서 제외**한다.
- 출력 파일:
  - `balance_analysis.json`, `balance_summary.json`
  - `ingest_qc.json` — 파일별 parse/중복/결측/자이로 단위 QC + 시간 동기화 QC
  - `normalized_input.npz` — 공통 그리드에 배치된 실제 샘플/NaN
  - `figures/01_pressure_contacts.png` ~ `05_rag_quality_gate.png` — 한글 라벨 5종

```bash
.venv/bin/python ml/experiments/balance_stability/run_csv_analysis.py \
  --left-csv /path/left.csv --right-csv /path/right.csv \
  --out-dir /path/to/output --gyro-units raw_lsb_8g_500dps
```

- 한쪽 CSV만 전달하면 단일 발 분석만 수행하고 양발 지표는 `null`·`unavailable`로 둔다.
- 현재 CSV 적재 기본 설정은 보정·검증 플래그가 모두 `false`이므로, 별도 검증된 설정 없이는 RAG 허용 지표가 자동으로 0개가 된다.

## 6. 한글 시각화

실제 오른발 결과는 `ml/experiments/balance_stability/outputs/figures_balance/`에, CSV 분석 결과는 각 출력 디렉터리의 `figures/`에 생성된다.

1. `01_pressure_contacts.png` — 압력 원시값, 4095 포화선, 접촉 상태, gap 음영
2. `02_pairing_gait_timing.png` — 기존/유효 쌍·교차주기 제외·재연결, heel→ball 지연(제외 쌍 빨간 X), 접촉 지속시간·간격
3. `03_gyro_quality.png` — 자이로 크기, 저회전 후보 구간, 접촉-자이로 정렬 비율
4. `04_bilateral_sensor_design.png` — heel-only vs 두 관측 지점 지지 비율, 측정 위치별 접촉 비율, 포화 결측 처리 민감도, 채널별 포화·품질
5. `05_rag_quality_gate.png` — 지표 그룹별 품질·RAG 포함/제외·사유 표

모든 그림에 "탐색적 분석 · 임상 진단 아님 · 품질 게이트를 통과한 지표만 RAG 근거로 사용" 문구를 넣었다.

## 7. 테스트 및 회귀 검증

- `ml/experiments/balance_stability/tests/` 전체 **20 passed**:
  - 기존 `test_balance_stability.py` 3개 유지
  - `test_balance_features.py` 13개: 히스테리시스/최소 지속시간/초기 접촉, 유효 합성 RAG, 교차주기 4쌍 제거·재연결, gap 쌍 제외, 포화/이벤트 부족, 0.5초 gap 600ms 회귀, NaN 결측, 시간 gap, 자이로, 양발 지지 기준 분리, 양발 gap 보류, 측정 위치·포화 진단, 실제 요약
  - `test_csv_analysis.py` 4개: CSV 중복/충돌/역순/결측/자이로 단위, 시간 동기화·offset·누락 무보간, ingest gate의 RAG 차단, CLI 양발 자동 분석·한글 그림 5종
- 실제 결과 비교 JSON: `outputs/validation_change_comparison.json`
- 기존 검증 기준은 완화하지 않았다. gap 기준은 1000ms→약 30ms로 강화했고, 검증 플래그 기본값은 그대로 `false`, saturation/heeling 기준도 유지했다.
- 루트 전체 pytest는 중첩 백엔드 복사본의 `psycopg` 미설치로 수집 단계에서 실패하는 기존 환경 문제가 남아 있다. 영향 범위 테스트(`tests/` + `ml/experiments/balance_stability/tests/`)는 별도로 실행해 확인한다.

## 8. 한계

- 현재 실제 데이터는 오른발만 있고 독립 정답이 없어 접촉 이벤트 정확도·보행 주기 정확도·양발 균형 타당도를 평가할 수 없다.
- FSR 포화와 ball 채널의 장시간 접촉 상태 때문에 접촉 시점·heel-ball 지연·지지 비율은 여전히 탐색적이며 RAG 근거가 아니다.
- 두 지점 센서로 발 전체 접지면을 관측할 수 없다. 발 전체 접지가 필요하면 중족·외측 등 추가 센서가 필요하다.
- 자이로 축·보정·임계값, FSR 보정·힘 매핑, 시간 동기화의 하드웨어 수준 검증은 아직 없다.
- CSV 동기화는 timestamp를 공통 시간축으로 간주하고 명시적 offset만 적용한다. 데이터 내용으로 clock offset을 자동 추정하지 않는다.

## 9. 재현

```bash
.venv/bin/python ml/experiments/balance_stability/run_balance_analysis.py
.venv/bin/python ml/experiments/balance_stability/compare_validation_changes.py
.venv/bin/python -m pytest -q ml/experiments/balance_stability/tests
```

- 이번 업데이트에서 기존 AI 모델·백엔드·프론트엔드·`web/`·`AI_RECORDS/`·`right_foot/field_eval/`은 수정하지 않았다. 변경은 `ml/experiments/balance_stability/` 내부 신규/독립 코드·문서·산출물에만 있다.
