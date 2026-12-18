# 보행 균형·안정성 분석 — 공개 데이터셋 조사 및 분석 가능성 검토

작업일: 2026-12-19 (KST) · 독립 실험 디렉터리: `ml/experiments/balance_stability/`
범위: 공개 데이터셋 조사와 현재 확보한 **오른발 실측 데이터**의 분석 가능성 검토까지. 기존 백엔드·프론트엔드·학습 모델·기존 `right_foot`·`field_eval` 산출물은 수정하지 않았다. 모델 재학습·새 모델·임계값 변경·임의 양발 생성도 하지 않았다.

## 0. 기존 모델·검증 결과 확인

- 현재 저장된 모델은 **걷기/서 있기(standing/walking) 분류**용이며, 압력+자이로를 이용한 **보행 균형·안정성 전용 모델은 없다.** 기존 SIMUL 2D 모델(활성 CNN-LSTM `simul-cnn-lstm-v1.0.0`, Macro F1 0.999694, 정확도 0.999788)과 오른발 전용 6채널 CNN-LSTM/2채널 magnitude CNN-LSTM/1D-CNN은 모두 보행 상태 분류 모델이다.
- 기존 오른발 실측 검증에서 두 딥러닝 모델(6ch CNN-LSTM vs 1D-CNN)이 함께 판정한 34개 창이 모두 반대였고, 실측 정답이 없어 모델·임계값 변경을 보류한 상태다. `field_eval/`의 2차 검증에서도 이 수치(34/34 불일치)와 raw CNN-LSTM 47 walking·0 standing·21 hold가 CSV 기준으로 재확인됐다.
- 기존 모델과 검증 산출물은 이번 작업에서 수정하지 않았고, 새로 학습·선정·임계값 조정을 하지 않았다. 이번 작업은 **공개 데이터셋 조사와 현재 데이터의 분석 가능성 검토**까지다.

## 1. 결론 요약

1. **우리 하드웨어와 정확히 같은 공개 데이터셋은 이번 조사에서 확인되지 않았다.** 공개 데이터는 대체로 압력 센서가 8~32개/발이고 64~100Hz이며 실험실 보행이나 특정 활동만 포함한다. 50Hz인 CAPPIMU는 IMU가 발이 아닌 신체 여러 부위에 부착되어 있다.
2. **기존 학습 모델을 재학습·교체하는 용도로 공개 데이터를 직접 사용하지 않는다.** 라이선스가 확인된 데이터도 센서 구성·주파수·동기화·대상이 달라 그대로 학습하면 도메인 이동 위험이 크다. 공개 데이터는 지표 정의·이벤트 검출·feature 비교의 외부 참고용으로만 검토한다.
3. **현재 오른발 실측 1개 파일에서 검증 가능한 것은 데이터 품질과 오른발 자이로 활동량의 탐색적 기술통계뿐이다.**
   - FSR ADC 4095 포화: 뒤꿈치 **46.64%**, 발볼 **74.55%**.
   - 두 센서 모두 포화 비율 10% 미만인 창은 **0/68개**, 50% 미만인 창은 **3/68개**뿐 → **뒤꿈치·발볼 압력 분포와 하중 이동 시간은 신뢰할 수 없음**.
   - 오른발 자이로 크기 평균 0.774 rad/s, p95 3.246 rad/s(초기 10초 bias 보정 시 평균 0.749 rad/s) — 마운트 축 미확인·단일 발이므로 **탐색적 기술통계**로만 사용.
4. **양발이 필요한 항목은 임의로 만들지 않는다.** 좌우 압력 분포, 좌우 접지 시간 차이/비대칭, 양발 보행 규칙성, 양발 회전 비대칭은 왼발 데이터가 없어 모두 `available:false`·`null`·사유로 기록했다. 독립 관찰 정답이 없으므로 실측 정확도·안정성/낙상 위험 판정도 하지 않는다.
5. **스마트폰 GPS는 현재 수집 데이터에 없다.** 위치 기반 보행 속도·야외 이동성 지표는 GPS 동의·시각 동기화가 확보될 때까지 `null`/미확인이다.
6. **위기 검토·RAG 복지 추천에는 "진단/점수"가 아니라 품질이 표시된 근거를 전달해야 한다.** 제안 스키마를 `outputs/rag_evidence_schema.json`에 정리했고, 현재 오른발 파일은 `feasibility_only_not_validated`로 표시해 양발·비포화·독립 정답이 확인된 지표만 RAG 근거로 쓰도록 규칙을 정했다.

## 2. 공개 데이터셋 조사 결과

상세 표·출처·라이선스 확인 사항은 [`datasets_survey.md`](datasets_survey.md)에 있다. 핵심만 정리하면:

| 후보 | 압력 | IMU | 샘플링 | 라벨/특징 | 직접 학습 적합성 |
|---|---|---|---|---|---|
| Smart-Insole (Sensors 2021, 29명: 건강인/노인/PD) | 16압력/발 (Moticon) | 인솔 내장 6축 | 100Hz | WST·TUG, MDS-UPDRS, 보행 이벤트 라벨 | **참고용.** 노인·PD 균형/보행 비교에 가장 의미 있으나 16압력·100Hz·IMU 내장으로 직접 학습 부적합. 라이선스 확인 필요 |
| Grouvel et al. (Sci Data 2023, 10명) | 16압력/발 + 3D 가속도·각속도 | 인솔 IMU + Physilog IMU 8개 | 256Hz→100Hz | 337 trials, 정상 성인, 다양한 보행/기능 과제 | **참고용.** 실험실 다중 센서·100Hz. 라이선스 확인 필요 |
| UCLM Multimodal Gait (Zenodo 22936249, 15명) | 32압력/인솔 + 가속도·자이로 | 인솔 내 IMU | 페이지 미기재(확인 필요) | 155 take, 19~30세, MoCap | **직접 학습 부적합.** CC BY 4.0 확인. feature/알고리즘 비교 참고 |
| Insole-GAITRite (Zenodo 19662017, 23명) | 32압력/인솔 + 가속도·자이로 | 인솔 내 | 64Hz | SP/NP/FP/STAND/SITDOWN, GAITRite | **직접 학습 부적합.** CC BY 4.0. 압력 이벤트 비교 참고 |
| CAPPIMU (GitHub, 30명 남성) | 8 FSR/발 (16) | 9축 IMU 9곳(발 아님, 정강이 위 등) | **50Hz** | 21개 활동(낙상·걷기·조깅 등) | **부적합.** 주파수는 같지만 IMU가 발에 없고 8압력/발·라이선스 미확인. 활동/낙상 사전학습 연구 후보로만 |
| DKU Smart Insole (GitHub, 14명) | 8압력/발(양발) | 6축 IMU/발(양발) | 원시 CSV 10ms≈**100Hz** | 걷기만, 임상 라벨·라이선스 미확인 | **직접 학습보다 참고.** 양발 압력+IMU 구조는 가깝지만 8압력/발·100Hz·소규모·라이선스 미확인 |
| MovePort (Figshare/IEEE) | 230압력/발 | IMU 6 + EMG 16 + MoCap | 미확인 | 재활·이상 보행 | **부적합(하드웨어 격차 큼).** 라이선스 미확인 |

**판단:** 위 데이터 중 우리의 4지점 FSR+발 1 IMU·50Hz·1초 전송·폰 핫스팟 구조와 동등한 것은 없다. 공개 데이터로 지표를 학습하는 경우 부위·채널 축소(32→2 압력), 주파수 변환, 다른 IMU 위치·축·단위·필터라는 도메인 이동이 발생한다. 따라서 **기존 모델 유지 원칙에 따라 공개 데이터를 새 학습/모델 변경에 사용하지 않고**, 라이선스가 명확한 데이터에 한해 후속 연구에서 feature·이벤트 검출의 외부 참고로만 사용한다. 균형·안정성 검증은 우리 하드웨어로 수집한 양발·비포화·독립 정답 데이터로 해야 한다.

## 3. 하드웨어·측정 범위·포화 관점

- 우리 구성: 발마다 FSR402 2개(뒤꿈치·발볼), MPU-6050 1개, ESP32-C3 Super Mini, 50Hz 측정·1초 전송, 좌우 독립 전송(휴대폰 핫스팟), 스마트폰 GPS는 별도 수집 예정.
- 기존 하드웨어 문서 기준: FSR402 감지 상한 약 2kgf, ESP32-C3 12비트 ADC 0~4095. MPU-6050은 팀 문서상 ±8g/±500°/s로 운용하지만 **실제 펌웨어 설정은 field_eval 기록표에서 확인해야 한다**(파일명으로 추정 금지).
- ADC 0~4095는 0·4095도 유효한 숫자이지만, 4095가 연속되는 구간은 **동적 범위 상실(포화)**이다. FSR402는 비선형이라 ADC를 kgf로 환산하지 않으며, 포화 구간에서는 하중 비율·체중·압력 크기를 추정하면 안 된다.
- 현재 오른발 파일의 포화가 심각해 **포화 이전의 "비포화 샘플만" 분석하는 것도 선택 편향**이 생긴다(예: 비포화 표본은 발이 들린 순간 쪽으로 치우칠 수 있음). 따라서 비포화 조건부 통계를 임상·균형 결론으로 사용하지 않는다.
- 개선 방향(구현 전 제안):
  1. 2kgf 상한을 넘는 피크를 측정할 수 있도록 FSR 분압비·센서 범위·기계적 인터페이스를 재검토하고, 무부하·체중 부하·보행 피크에서 **4개 센서 각각** ADC 분포를 실측해 유효 동적 범위를 확보한다. 포화를 소프트웨어로 보정하거나 4095를 정답·체중으로 바꾸지 않는다.
  2. 12비트 ADC 분해능·노이즈·샘플링(50Hz)과 1초 무선 전송 지연을 보정한다. 현재 50Hz는 3~5Hz 보행 주파수에는 충분할 수 있으나, 접지 순간(heel strike) 이벤트 시각 해상도는 20ms(±8ms 지터) 한계가 있으므로 좌우 접지 시간 차이는 최소 수십 ms 이상일 때만 신뢰한다.
  3. 좌우 보드 공통 시각(`t0_ms`)·시계 오차·패킷 손실을 검증하고, 가능하면 핫스팟 경유 대신 로컬 버퍼·타임스탬프를 기록한다.
  4. GPS는 보행 속도·야외 거리 추정에만 별도 사용하고, 실내 보행 이벤트·압력 정답과 혼합하지 않는다. 위치정보는 별도 동의·최소 수집·비식별화한다.

## 4. 현재 오른발 실측 데이터 분석 가능성 (실행 결과)

실행: `.venv/bin/python ml/experiments/balance_stability/analyze_right_foot.py` (읽기 전용 입력 `ml/experiments/right_foot/outputs/actual_processed.npz`). 상세: `outputs/right_foot_feasibility_summary.json`, 창별 품질 `outputs/right_foot_window_quality.csv`.

### 4.1 데이터 범위
- 1명·1세션·오른발만, 3,450샘플, 68.98초, 50Hz, 68개 2초 창(기존 처리), 왼발·GPS·독립 관찰 정답 없음. 원시 파일의 펌웨어 설정·축·필터는 미확인. 단일 파일 결과를 일반화하지 않는다.

### 4.2 검증·탐색 가능한 항목

| 항목 | 결과 | 해석 제한 |
|---|---|---|
| FSR ADC 포화(검증) | 뒤꿈치 46.64%, 발볼 74.55% 샘플이 4095 | 데이터/센서 품질 지표. 포화는 하중·낙상 징후가 아님 |
| 창별 동시 비포화(검증) | 두 센서 모두 포화<10%: 0/68창, <50%: 3/68창, ≥50%: 24/68창 | 압력 분포·하중 이동을 계산할 신뢰 구간이 거의 없음 |
| 비포화 표본 조건부 통계(탐색) | 두 센서 모두 비포화 양수 741/3,450샘플; ball 비율(발볼/(뒤꿈치+발볼))은 이 표본에서만 중앙값 0.9988 | 비포화 표본 선택 편향으로 **균형 지표로 사용 금지** |
| 오른발 자이로 활동량(탐색) | 크기 평균 0.774 rad/s, 표준편차 1.144, p95 3.246; 초기 10초 bias 보정 시 평균 0.749 rad/s; 프레임 간 각속도 변화 p95 58.1 rad/s² | 발 부착 축 미확인·단일 발. 회전 각도·방향·좌우 비대칭·균형 불안정으로 해석하지 않음 |

### 4.3 현재 데이터로 산출하지 않은 항목 (`available:false`, 사유)

| 필요한 분석 | 현재 상태 | 사유 |
|---|---|---|
| 좌우 압력 분포 | 미산출 | 왼발 데이터 없음 |
| 좌우 접지 시간 차이·비대칭 | 미산출 | 왼발 데이터 없음 |
| 뒤꿈치→발볼 하중 이동 시간 | 미산출 | 압력 포화 심각(양발 센서 모두 <10% 포화인 창 0/68), 독립 접촉 정답 없음 |
| 걸음 간격·보행 규칙성·케이던스 | 미산출 | 양발 보행 이벤트·독립 관찰 timestamps 없음, 압력 포화 |
| 발 회전(요/턴 각도)·회전 비대칭 | 미산출 | 단일 발, 장착 축 미확인, 왼발 없음 |
| 균형 불안정 징후/낙상 위험 | 미산출 | 임상·낙상 정답 및 검증된 임계값 없음, 압력 품질 미달 |
| GPS 보행 속도·야외 이동 거리 | 미산출 | GPS 데이터 없음(별도 수집 예정) |

**현재 할 수 있는 것:** 위 데이터 품질·포화 통계, 오른발 자이로 활동량의 탐색적 요약, 향후 양발 수집 시 사용할 feature/envelope/품질 게이트 설계.
**현재 할 수 없는 것:** 좌우 균형 평가, 보행 규칙성의 임상적 해석, 낙상 위험 예측, "균형 불안정" 자동 판정.

## 5. 위기 검토·RAG 기반 복지서비스 추천을 위한 지표·출력 항목

원칙: 분석 결과는 **진단이나 자동 위기 확정이 아니라, 품질과 한계가 표시된 근거**다. RAG는 이 근거 문서와 상담·복지 자료를 함께 검색하되, 근거가 `null`인 필드를 문장으로 채우지 않는다. 전체 제안 스키마는 `outputs/rag_evidence_schema.json`(JSON Schema)에 있다.

### 5.1 분석 지표 (향후 양발·비포화·독립 정답 확보 시)

| 영역 | 지표 | 정의(제안) | 필요 조건/품질 게이트 |
|---|---|---|---|
| 압력 균형 | `left_load_ratio`, `right_load_ratio` | 일정 창에서 좌·우 뒤꿈치+발볼의 상대 하중 비율. FSR은 상대값이며 kgf 아님 | 양발 모두 유효, 4센서 포화 비율 임계 이하(사전 고정), 보정·축 확인 |
| 부위 분포 | `left_heel_ball_ratio`, `right_heel_ball_ratio` | 같은 발 뒤꿈치 대 발볼 상대 비율(포화 없는 창) | 4센서 비포화, 센서별 보정 기준 확인 |
| 하중 이동 | `heel_to_ball_transition_ms_left/right` | 접지 중 뒤꿈치 접촉 시작→발볼 접촉 시작 지연 | 압력 비포화·접촉 이벤트 신뢰, 관찰/영상 정답 권장 |
| 좌우 시공간 | `left_right_contact_time_difference_ms`, `contact_time_asymmetry_pct` | 좌우 접지 시간 차이/정규화 비대칭 | 양발 보행 이벤트 동기화, 독립 정답 |
| 시간 | `step_interval_mean_ms`, `step_interval_cv`, `cadence_steps_per_min` | 양발 번갈아 접촉 간격 평균·CV, 분당 걸음 | 양발 이벤트, 50Hz 한계(20ms) 고려 |
| 규칙성 | `gait_regularity`(정의 고정 필요) | 예: 정상 보행 구간 stride/step interval의 CV·자기상관·샘플 엔트로피 중 사전 선택한 하나 | 독립 정답·비포화·양발. 임상 컷오프는 별도 검증 전 사용 금지 |
| 회전 | `right/left_gyro_magnitude_mean_rad_s`, `turn_or_yaw_angle_deg` | IMU 각속도 크기/축 보정 후 회전 변화 | 장착 축·보정 확인, 양발. 축 미확인 시 magnitude만 탐색적 |
| 위치 | `walking_speed_m_s`, `outdoor_distance_m` | 스마트폰 GPS와 보행 세션 시각 정렬 | GPS 동의·시각 동기화 품질 확인. 실내 보행 정답과 혼합 금지 |
| 품질 | `valid_seconds`, `valid_window_count`, `pressure_saturation_ratio`, `missing_reasons` | 신뢰 가능한 관측량·포화·결측 사유 | 항상 함께 출력 |

### 5.2 출력 항목 (RAG/위기 검토용)

1. **세션 품질**: `source`(arduino_realtime/sensor_simulator/virtual_demo_30d/simul_public_replay), `time_range`, `bilateral_coverage`, `valid_seconds`, `valid_window_count`, `pressure_saturation_ratio`, `imu_calibration_status`, `missing_reasons`.
2. **지표 블록**: `pressure_balance`, `gait_temporal`, `rotation`, `location` — 각 값은 숫자 또는 `null`+사유. 품질 미달이면 숫자를 만들지 않는다.
3. **검토 플래그 `review_flags[]`**: 각 항목 `{code, label, evidence_metric, value, unit, quality, evidence_ids, note, not_for_diagnosis:true}`. 예: `pressure_saturation_unreliable`, `left_foot_missing`, `high_gait_variability_watch`(추후 검증), `low_activity_watch`(기존 활동 기준선에서만). **점수·등급 없음.**
4. **위기 검토 `crisis_review`**: `{decision:"not_computed"|"human_review_requested"|"no_flag_from_balance_metrics", trigger_code, evidence_ids, reason, requires_human_review:true}`. 규칙 기반 트리거는 근거가 있을 때만; 응급/낙상 확정은 사람이 확인한다.
5. **RAG 문서 `rag_document`**: `{doc_id, document_type:"balance_stability_evidence", text, structured_metrics, quality, citations[], review_recommended, disclaimer}`. `text`에는 확인된 수치·기간·품질·null 사유만 쓰고 "파킨슨/낙상 위험/균형 이상" 같은 진단·위험 단정 표현을 쓰지 않는다.
6. **복지 추천 맥락 `welfare_recommendation_context`**: `support_needs_candidates`(예: mobility_support, meal_support, home_care, social_connection — 모두 "확인 필요" 후보), `preferences_from_user`, `region`, `evidence_ids`, `eligibility_confirmed:false`. RAG는 지표만으로 자격·이용 여부를 확정하지 않고, 상담·복지 조회 결과를 함께 인용한다.
7. **품질/한계 메타**: `schema_version`, `not_for_diagnosis:true`, `data_limitations[]`(단일 발, 단일 세션, 포화, 정답 없음 등).

### 5.3 현재 파일에 대한 RAG 출력 예 (실제 값)

- `quality.status`: `single_foot_only` + `pressure_saturation_high`; `valid_window_count`: null(균형 지표용) 등.
- `pressure_balance`: 모든 비대칭·하중 비율·하중 이동 시간 `null`; 사유 `["pressure_saturation", "left_foot_missing"]`.
- `gait_temporal`: 모든 값 `null`; 사유 `["no_bilateral_events", "pressure_saturation"]`.
- `rotation`: 오른발 자이로 크기 평균·p95만 탐색적 제공, `yaw_or_turning_available:false`.
- `instability`: `validated_flag:null`, 사유 `no_clinically_validated_labels_or_thresholds`.
- `welfare_recommendation_context`: 지표에서 자동 추천하지 않음; 상담/복지 조회에서 확인된 내용만 사용.
- 이 파일은 `feasibility_only_not_validated`로 표시해 RAG가 이를 위기/복지 추천의 확정 근거로 검색·인용하지 않도록 한다.

## 6. 다음 단계(제안 — 이번에는 조사·가능성 검토까지)

1. **양발 실측 프로토콜 확정**: 같은 시작 시각(`t0_ms`)으로 좌우 보드 동기 수집, 정지·보통·느린 보행, 180° 회전, TUG 등; 각 구간을 영상/수동 계수로 독립 라벨링. 최소 2회 이상·가능하면 다른 참가자.
2. **하드웨어 동적 범위 개선**: 4개 FSR402 포화가 10%를 넘지 않도록 분압·기계 구조·FSR 모델·ADC 설정 검토. 개선 전 데이터는 `pressure_quality=saturation`으로만 기록.
3. **공개 데이터 라이선스·샘플링 확정 후 참고 실험**: Smart-Insole(라이선스 확인), Insole-GAITRite/UCLM(CC BY 4.0), Grouvel(라이선스 확인)에 대해 feature 정의·이벤트 검출 비교. 어떤 경우에도 기존 모델을 덮어쓰지 않고 별도 실험 디렉터리에서 진행.
4. **RAG/위기 검토 연계**: `rag_evidence_schema.json`에 맞춰 분석 결과를 저장하고, 복지서비스 RAG는 `quality`·`citations`·`not_for_diagnosis`를 조건으로 검색. 자동 위기 확정/외부 연락은 하지 않는다.

## 7. 이번 작업 산출물
- `datasets_survey.md` — 공개 데이터셋 상세 조사·출처·라이선스 확인 사항
- `REPORT.md` — 이 보고서
- `analyze_right_foot.py` — 현재 오른발 처리 데이터 읽기 전용 가능성 분석
- `outputs/right_foot_feasibility_summary.json` — 현재 데이터의 검증/탐색/미산출 항목과 사유
- `outputs/right_foot_window_quality.csv` — 68창별 FSR 포화·자이로 크기 요약
- `outputs/rag_evidence_schema.json` — 위기 검토·RAG 복지 추천용 출력 스키마(제안)
- `tests/test_balance_stability.py` — 분석 결과 품질 게이트·비생성 원칙 테스트
