# 오른발 독립 실측 평가 준비 (`field_eval`)

새로 측정한 오른발 아두이노 CSV와 **별도 관찰 기록**이 들어오면, 기존과 같은 기준으로 두 딥러닝 모델(6채널 CNN-LSTM, 2채널 magnitude CNN-LSTM)과 1D-CNN(역전 확인용)을 비교할 수 있게 만든 오프라인 평가 도구이다.

- **이번 작업의 상태: 준비 완료 · 실측 검증 완료 아님.** 새 독립 실측 파일과 관찰 정답이 아직 없으므로 실제 현장 정확도·F1은 아직 산출하지 않았다.
- 기존 `REPORT.md`, `analysis/REPORT.md`, `analysis/field_validation_form.md`, `analysis/field_validation_template.csv`, `run_actual_inference.py`, `analysis/compare_magnitude_validation.py`, 모델 로더, 예측 CSV, 원본 데이터, 모델 파일은 **수정하지 않았다**.
- 새 코드·양식·결과는 모두 이 디렉터리(`ml/experiments/right_foot/field_eval/`) 아래에만 있다. `app/`, `static/`, `web/`, 발표 DB, `telescopefish-backend-v3/`, `AI_RECORDS/`는 건드리지 않았다.
- 모델 재학습·새 모델 선정·임계값 변경·임의 축 회전·양발 서비스 편입은 하지 않았다. 왼발을 복제하거나 0으로 채워 양발 12채널 모델에 넣지 않는다. 외부 호출/GPU 작업 없음. 기존 `.venv` 사용.

---

## 1. 먼저 확인한 정정 결과

### 1.1 공개 SIMUL 연속 검증 — 3,773이 아니라 전체 3,776

`analysis/outputs/magnitude_validation_continuous_predictions.csv` 전체 행을 다시 집계했다. (기존 CSV만 재집계, 모델 실행 없음)

| 항목 | 값 |
|---|---:|
| 전체 후보 창 | **3,776** |
| 6ch CNN-LSTM 보류 | **7** (0.1854%) |
| 2ch magnitude CNN-LSTM 보류 | **8** (0.2119%) |
| 두 모델 동시 보류 | **3** (0.0794%) |
| 둘 중 하나라도 판정(OR) | 3,773 ← 기존 표의 숫자 |
| 두 모델 모두 판정(AND, 실제 공통) | **3,764** |

- 원인: `analysis/compare_magnitude_validation.py:142`의
  `common = all_df[all_df["cnn_lstm_6ch_label"].notna() | all_df["mag_2ch_label"].notna()]`
  가 **OR** 마스크여서 동시 보류 3개만 빠진 3,773을 만들었고, 이를 ‘공통 창’으로 표기했다.
- 같은 스크립트 `metrics_block`(51~61행)은 `valid = df[df[col].notna()]`로 다시 걸러 accuracy·macro_f1을 계산했다. 그래서 기존 표의 accuracy·macro_f1 값은 각 모델의 own-classified 값과 같았지만, windows/hold_count/hold_rate는 전체 3,776 기준 보류(7, 8)가 아니라 OR 집합 안의 보류(4, 5)로 표시됐다.

정정된 공개 SIMUL 검증 지표:

| 모델 | 기준 | 분모(판정 창) | 보류(전체 3,776 기준) | 정답 standing/walking | Accuracy | Macro F1 |
|---|---|---:|---:|---|---:|---:|
| 6ch CNN-LSTM | own classified | 3,769 | 7 (0.1854%) | 828 / 2,941 | 0.983815 | 0.976387 |
| 6ch CNN-LSTM | both-classified(AND) | 3,764 | 0 | 826 / 2,938 | 0.984857 | 0.977888 |
| 2ch magnitude CNN-LSTM | own classified | 3,768 | 8 (0.2119%) | 826 / 2,942 | 0.985138 | 0.978273 |
| 2ch magnitude CNN-LSTM | both-classified(AND) | 3,764 | 0 | 826 / 2,938 | 0.985654 | 0.979025 |

혼동행렬·클래스별 precision/recall·보류율 정의는 `public_validation_correction.md`·`.json`·`.csv`에 있다. **이 수치는 공개 SIMUL 검증 참여자 5명 대상이며 실제 현장 성능이 아니다.**

### 1.2 실제 오른발 파일(기존 예측 CSV) — raw와 bias_corrected 분리

`outputs/actual_predictions_right_models.csv`에서 `input_variant=raw`와 `bias_corrected`를 섞지 않고 다시 집계했다. **정답 라벨이 없어 실측 정확도·F1은 미산출**이다.

| 입력 변형 | 모델 | walking 확률 min / median / max | argmax(보류 전) standing/walking | 0.70 결과 walking/standing/hold |
|---|---|---|---|---|
| raw | 6ch CNN-LSTM | 0.564313 / 0.941522 / 0.991607 | 0 / 68 | **47 / 0 / 21** |
| raw | 1D-CNN (역전 확인용) | 0.012052 / 0.112031 / 0.637976 | 66 / 2 | **0 / 55 / 13** |
| raw | LR (보조) | 0.000008 / 0.380081 / 0.967524 | 41 / 27 | 14 / 32 / 22 |
| bias_corrected | 6ch CNN-LSTM | 0.578348 / 0.943997 / 0.991537 | 0 / 68 | 47 / 0 / 21 |
| bias_corrected | 1D-CNN | 0.012041 / 0.109712 / 0.617073 | 67 / 1 | 0 / 55 / 13 |
| bias_corrected | LR | 0.000005 / 0.202505 / 0.936945 | 59 / 9 | 2 / 45 / 21 |

- raw 두 딥러닝 모델(6ch CNN-LSTM vs 1D-CNN): 둘 다 판정 **34창**, 불일치 **34창**, 동시 보류 0창. bias_corrected도 34창/34창 불일치.
- 기존 보고서와 차이(새 정정표에 기록, 기존 파일은 보존):
  - CNN-LSTM raw 확률 범위: 보고서 0.570 / 0.942 / 1.0 → CSV 기준 **0.564313 / 0.941522 / 0.991607**. 0.70 결과(47/0/21)는 동일.
  - 1D-CNN raw argmax: 보고서 “68/68 standing” → CSV 기준 **66 standing / 2 walking**(0.70 적용 후 55/0/13은 동일).
- 기존 자유 보행 기록에는 구간 정답·실제 걸음 수가 없다. 초기 정지 추정 구간이나 모델의 걷기 판정을 정답으로 확대하지 않는다. **실측 정확도·F1은 여전히 미산출**이다.

전체 표: `public_validation_correction.md` / `.json` / `.csv`

### 1.3 두 가지 "재현"의 구분

| 구분 | 스크립트 | 결과 파일 | 모델 실제 실행 |
|---|---|---|---|
| 기존 CSV만 다시 집계 | `recompute_public_validation.py` | `public_validation_correction.*` | 아니오 |
| 기존 입력에서 모델 재실행 재현 | `verify_reproduction.py` | `results/reproduction_check.json` | **예 (CPU)** |

- `verify_reproduction.py`는 기존 `outputs/actual_processed.npz`의 `windows_raw`/`windows_bias_corrected`로 세 모델을 실제 재실행해 기존 예측 CSV와 비교했다. 6개 조합(3모델 × 2변형) 모두 라벨·hold 상태 불일치 0, 최대 확률 차 ≤ 1e-6(실제 약 1e-7)로 재현됐다.
- 기존 원시 CSV가 로컬 기본 경로에 있으면 문서 기준 ±8g/±500°/s 변환 가정을 **회귀 재현용으로만** 적용해 68창이 기존 `npz`와 동일하게 만들어지는지도 확인했다(창 값 최대 차 0). 이는 현장 펌웨어 설정을 확인한 것이 아니므로 새 평가에서는 반드시 기록표의 확인값을 사용해야 한다.
- 모델·정규화 파일 해시: `frozen_eval_config.json` + `results/model_hashes.json` / `results/reproduction_check.json`. 해시가 바뀌면 CLI가 평가를 거절한다.

---

## 2. 새 측정을 받을 때 준비물

### 2.1 원시 센서 CSV
- 필수 헤더(순서 포함): `t_ms,ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball`
- `t_ms`는 0에서 시작하지 않아도 된다(보드 t_ms 절대 기준 그대로 사용). `#` 주석 줄과 UTF-8 BOM 허용.
- 50Hz, 2초 100시점(20ms 간격), 1초 이동, ±8ms 허용.
- 중복·결측·재부팅 의심·역순·경계 초과 지터·IMU 누락을 구분해 기록하며, 이전 샘플 복제·0 채움·보간·리샘플로 채우지 않는다. 입력 불량 창은 모델에 넣지 않고 `input_invalid`로 따로 센다(모델의 저신뢰도 hold와 별개).
- FSR ADC는 모델 입력·행동 정답·걸음 수 어디에도 쓰지 않는다.

### 2.2 34열 기록표 (한 파일에 record_type 하나)
기존 헤더 34열을 순서까지 그대로 사용한다. `csv.DictWriter`로 모든 행이 정확히 34열이며, 관찰 전 횟수는 **빈칸**이다.

- 최종 평가용: `field_validation_final_evaluation_34col.csv` (EV-01 정지 10초, EV-02 보통 20걸음, EV-03 정지 10초, EV-04 느린 20걸음, EV-05 정지 10초; `action_expected`는 계획일 뿐 정답이 아님)
- 보정용: `field_validation_calibration_34col.csv` (CAL-01/CAL-02/CAL-03)
- 두 기록은 **별도 파일·별도 `record_id`·별도 원시 센서 CSV**여야 한다.

기록표에서 채워야 할 주요 항목:
- `record_id`, `foot`(`right`), `output_format`, `mpu_accel_range_g`, `mpu_gyro_range_dps`, `sampling_hz`/`source_fs_hz`(확인 시 50), `firmware_filter`, `firmware_calibration`, `mount_axis_mapping`, `clock_sync_method` 등.
- `output_format`은 다음 중 확인된 값만 인정한다.
  - `register_lsb`: MPU-6050 레지스터 정수출력이고 **±8g·±500°/s로 확인된 경우만** 가속도 `raw/4096×9.80665`, 각속도 `raw/65.5×π/180`을 각각 **정확히 1회** 적용한다. 범위가 16g 등 다르거나 미확인·빈칸이면 거절한다.
  - `physical_si`: 이미 m/s²(중력 포함)·rad/s로 확인된 출력. 변환하지 않는다.
- 필터·펌웨어 보정·장착 축이 미확인이면 `미확인`/`unknown`으로 남긴다. 변환은 하지 않지만 요약에 `unconfirmed_fields`로 표시된다. **파일명만 보고 설정을 확정하지 않는다.** 파일명에 `8g_500dps`가 있어도 기록표가 미확인이면 거절된다.
- 34열 기록표의 `segment_start_time`/`segment_end_time`은 사람이 읽는 기록용이며, **정답 계산에는 별도 관찰 라벨 파일**을 사용한다. 두 칸에는 가능하면 보드 `t_ms`와 같은 기준의 정수 ms로 적는다(예: `36001`).
- 34열 기록표의 관찰 횟수 칸을 채워도 정답 계산에는 쓰지 않는다(경고만 표시). 정답은 아래 관찰 라벨 파일이 기준이다.

### 2.3 별도 관찰 라벨 파일 (`observation_labels_template.csv`)
34열을 유지하면서 계획과 실제 관찰을 분리한다. 34열 기록표의 `action_expected`는 절대 정답으로 쓰지 않는다.

헤더:
`record_id,segment_id,observed_action,gait_type_observed,segment_start_ms,segment_end_ms,time_base,clock_sync_evidence,observer,observer_confirmed,observed_right_heel_contacts,observed_right_ball_contacts,observed_right_total_contacts,observed_both_feet_total_steps,contact_definition,video_ref,notes`

확정 정답 인정 규칙(모두 만족해야 함):
1. `observer_confirmed` = `yes`
2. `observed_action` = `standing` 또는 `walking` (**실제 관찰 결과**; `unknown`/빈칸 불가)
3. `segment_start_ms`·`segment_end_ms`: 보드 `t_ms`와 같은 기준의 ms 숫자, `end > start` (**시작 포함, 끝 제외** `[start, end)`)
4. `time_base` = `board_t_ms` 또는 `synced_to_board_t_ms`. `synced_to_board_t_ms`는 `clock_sync_evidence`가 비어 있지 않아야 하며, `other_clock`/빈칸은 미확정으로 제외한다.
5. 확정 구간끼리 시간이 겹치면 오류로 거절한다.

안내:
- 관찰자는 **정지 10초 → 보통 20걸음 → 정지 10초 → 느린 20걸음 → 정지 10초**의 실제 시작·끝을 보드 `t_ms`와 같은 기준의 ms로 기록한다. 어림 시간(스톱워치의 초 단위 어림값)을 쓰지 않는다. 다른 시계를 썼다면 보드 시각으로의 동기화 근거(`clock_sync_evidence`)를 적는다.
- `gait_type_observed`: 걷기 구간이면 `normal_walk`(보통) 또는 `slow_walk`(느린), 서기 구간이면 `not_applicable`. 보통·느린 보행별 검출률은 이 값이 확인된 구간만 계산한다.
- `observed_right_total_contacts`(실제 오른발 접촉 횟수)와 `observed_both_feet_total_steps`(양발 총걸음)는 **별도 열**이다. 관찰 전에는 빈칸으로 둔다(0으로 채우지 않음). **20걸음을 오른발 10회로 자동 가정하지 않는다.** 접촉 정의는 `contact_definition`에 적는다.
- 압력 ADC 포화값·모델이 예측한 walking 창 개수는 걸음 수/행동 정답으로 쓰지 않는다.
- 확정 라벨이 하나도 없으면 정확도·F1·검출률·지연은 모두 null이며, 데이터 품질·예측 확률·모델 불일치까지만 출력된다.

---

## 3. 새 측정 CSV 평가 — 복붙용 명령

관찰 정답이 준비된 경우:

```bash
.venv/bin/python ml/experiments/right_foot/field_eval/evaluate_field.py --sensor-csv /path/to/final_evaluation.csv --records /path/to/final_records_34col.csv --observations /path/to/final_observations.csv --out-dir ml/experiments/right_foot/field_eval/results/final_evaluation_run1
```

보정용 기록과의 중복 여부까지 함께 확인하려면(권장 — 같은 원시 내용/같은 record_id를 거절):

```bash
.venv/bin/python ml/experiments/right_foot/field_eval/evaluate_field.py --sensor-csv /path/to/final_evaluation.csv --records /path/to/final_records_34col.csv --observations /path/to/final_observations.csv --out-dir ml/experiments/right_foot/field_eval/results/final_evaluation_run1 --calibration-records /path/to/calibration_records_34col.csv --calibration-sensor-csv /path/to/calibration.csv
```

관찰 정답 파일이 아직 없으면 `--observations`를 빼고 실행한다(정확도·F1은 null, 품질·확률·불일치만 출력):

```bash
.venv/bin/python ml/experiments/right_foot/field_eval/evaluate_field.py --sensor-csv /path/to/final_evaluation.csv --records /path/to/final_records_34col.csv --out-dir ml/experiments/right_foot/field_eval/results/final_evaluation_predictions_only
```

- 보정용 기록표를 대상으로 실행하면 `calibration_mode_no_final_metrics`로 종료하며 모델을 실행하지 않는다(최종 평가 지표와 무관).
- 종료 코드: `0` 정상(정답 없음 포함), `2` 입력 양식/메타데이터/분리 규칙 위반(오류 코드와 메시지 출력), `1` 예상 밖 오류.
- `--records`에 `record_id`가 비어 있거나 행마다 다르면 거절된다. 템플릿을 복사해 기록한 뒤 사용한다.

### 출력 파일 (`--out-dir` 아래)
| 파일 | 내용 |
|---|---|
| `run_summary.json` | 상태, 입력 해시, 고정 설정·모델 해시 검증, 단위 변환 계획, 데이터 품질, 창 수, 라벨 수, 모델별 혼동행렬·Macro F1·보류율·보행 검출률·전환 검출/지연, 모델 불일치, 경고·한계 |
| `window_predictions.csv` | 모든 후보 창의 입력 품질·라벨 상태·세 모델 확률·argmax·0.70 판정·hold 사유 |

### 상태 값 구분
- `evaluated_with_confirmed_labels`: 확정 관찰 정답으로 지표 계산(정답이 일부 부족한 세부 지표는 null+사유).
- `predictions_only_no_confirmed_labels`: 확정 관찰 정답 없음. 정확도·F1·검출률·지연 null.
- `calibration_mode_no_final_metrics`: 보정용 기록 검증만 수행, 모델 미실행.
- CLI 종료 코드 2: 잘못된 열 수·헤더·record_type 혼합·record_id 누락/혼재·발/단위 설정 미확인·보정/평가 중복 등.

---

## 4. 판정 규칙 (고정)

- 모델 입력 순서: `ax, ay, az, gx, gy, gz` (가속도 m/s²·중력 포함, 각속도 rad/s).
- 2채널 magnitude: 각 시점에서 `sqrt(ax²+ay²+az²)`, `sqrt(gx²+gy²+gz²)` → `(N,2,100)`. 모델 내부 정규화는 체크포인트에 저장된 train 통계 그대로 1회.
- 1D-CNN은 역전 확인용 비교 모델이며 선택·주 결론에 사용하지 않는다.
- 보류: `max(prob_standing, prob_walking) < 0.70`이면 hold. **0.70과 같으면 hold 아님**(분류). argmax는 `prob_walking >= prob_standing`이면 walking.
- 보류율 분모: 별도 표기가 없으면 stable labeled model-input-valid 창 수. 혼동행렬·accuracy·Macro F1의 분모는 그중 **보류하지 않은(classified)** 창 수. 입력 불량 창은 모델 추론 대상이 아니므로 보류 집계와 별도.
- Macro F1은 두 클래스 모두 정답에 있고 분류된 창이 있을 때만 계산하며, 한 클래스가 정답에 없으면 null + 사유.
- 라벨 구간은 `[start,end)` (시작 포함, 끝 제외). 창 coverage는 `[grid_start, grid_start+2000ms)`이며 슬롯은 20ms 간격 100개(마지막 샘플 +1980ms).
- **stable**: 창 coverage 전체가 정확히 하나의 확정 관찰 구간 안에 들어옴 → 혼동행렬·정확도·Macro F1에 사용.
- **transition_boundary**: 확정 구간과 겹치지만 경계를 걸치거나 두 구간 이상에 걸침 → 안정 구간 지표에서 제외하고 전환 평가에만 사용.
- **unlabeled**: 확정 관찰 구간과 겹치지 않음 → 지표 제외.
- 전환 이벤트: 인접 확정 구간이 **정확히 맞닿고**(prev.end == next.start) 관찰 동작이 바뀐 경우만 인정. 경계를 `b`라 할 때, 모델 입력이 유효한 창 중 `b < window_end_ms <= 도착 구간 끝`인 창을 창 끝 시각 순으로 탐색해, 처음으로 보류가 아니며 도착 동작으로 예측한 창을 검출로 본다. 지연 = `(window_end_ms - b)/1000`초. `window_end_ms = grid_start + 2000ms`. hold는 검출로 세지 않는다. 후보 창이 하나도 없으면 missed가 아니라 `not_assessable`로 센다. 시작(`standing→walking`)과 정지(`walking→standing`)를 분리해 검출률·평균/중앙 지연·놓친 수를 낸다.
- 걷기 보행 유형 검출: 확정 walking 구간 중 `gait_type_observed`가 `normal_walk`/`slow_walk`인 구간마다 stable labeled 유효 창 중 하나라도 walking으로 분류되면 검출. 해당 구간이 없으면 null+사유.
- 정답이 부족하거나 사례가 없으면 숫자를 0으로 채우지 않고 `null`과 `reason`을 남긴다.

전체 고정 규칙은 `frozen_eval_config.json` 참조.

---

## 5. 고정 설정 검증과 해시

- `frozen_eval_config.json`: threshold 0.70, window/slot 규칙, 전처리(단위 변환 1회, bias/filter/axis rotation/resampling 없음), 라벨·전환 평가 규칙, 모델 3개와 정규화 메타데이터의 SHA-256.
- `verify_frozen_artifacts()`가 평가 전에 해시를 확인하며 하나라도 다르면 `frozen_config_hash_mismatch`로 종료한다.
- 현재 해시 검증 결과: `results/model_hashes.json`(all_match=true). `results/reproduction_check.json`에도 config SHA-256과 아티팩트 해시가 기록된다.
- 보정용 calibration 데이터는 최종 평가 모델 입력값·스케일·임계값을 바꾸는 데 사용하지 않는다(이 버전의 전처리는 확인된 단위 변환만 수행).

---

## 6. 테스트와 결과물

```bash
.venv/bin/python -m pytest -q ml/experiments/right_foot/field_eval/tests
# 이 작업에서 실행한 결과는 results/test_run.txt 참조
.venv/bin/python ml/experiments/right_foot/field_eval/recompute_public_validation.py
.venv/bin/python ml/experiments/right_foot/field_eval/verify_reproduction.py
```

합성 테스트가 확인하는 항목:
- 34열 template 헤더 일치, 모든 행 34열, 필드 위치, 관찰 전 횟수 빈칸
- 잘못된 열 수(기록표·센서), 헤더 불일치, record_type 혼합, record_id 누락/혼재
- 파일명이 아니라 확인된 기록표 설정만으로 단위 변환을 결정하며, 미확인/잘못된 범위·왼발은 거절
- 보정/평가 같은 record_id·같은 원시 내용 해시 거절
- 0이 아닌 시작 t_ms, ±8ms 허용/±9ms 초과, 중간 결측, IMU 누락, 중복 timestamp, 재부팅 의심, 역순 구분
- 입력 불량(input invalid)과 모델 hold 분리
- 0.70 경계(0.70은 분류, 0.6999는 hold), 정답 없음/모두 hold/한 클래스 부재 시 null과 사유
- stable vs transition boundary 구분, transition 지연 = 창 끝-경계, hold 미검출, missed/not_assessable, normal/slow 검출 및 null 사유
- `action_expected`를 바꿔도 관찰 라벨이 우선함
- CLI 정상(정답 있음/없음), 보정 모드 모델 미실행, 기존 예측 모델 재실행 재현, 공개 검증 정정 수치

### 디렉터리 산출물
| 파일 | 설명 |
|---|---|
| `evaluate_field.py` | 새 실측 평가 CLI (외부 패키지 추가 없음) |
| `recompute_public_validation.py` | 기존 CSV 재집계 정정표 생성(모델 미실행) |
| `verify_reproduction.py` | 기존 처리 입력으로 모델 실제 재실행·재현 확인 |
| `make_templates.py` | 34열 기록표·관찰 라벨 양식 재생성 |
| `field_validation_final_evaluation_34col.csv` | 최종 평가용 34열 기록표 |
| `field_validation_calibration_34col.csv` | 보정용 34열 기록표 |
| `observation_labels_template.csv` | 별도 관찰 라벨 양식 |
| `public_validation_correction.md/.json/.csv` | 공개 SIMUL 검증·실제 CSV 재집계 정정표 |
| `frozen_eval_config.json` | 고정 전처리·임계값·label/event 규칙·아티팩트 해시 |
| `results/reproduction_check.json` | 모델 재실행 재현성 결과(실제 실행) |
| `results/model_hashes.json` | 아티팩트 해시 검증 결과 |
| `results/test_run.txt` | pytest 실행 결과 기록 |
| `SUMMARY.md` | 한 페이지 요약 |
| `records.py`, `signal_qc.py`, `models.py`, `evaluation.py`, `pipeline.py`, `public_validation.py`, `metrics.py`, `config.py`, `errors.py` | 구현 모듈 |
| `tests/test_field_eval.py` | 합성·CLI·재현·정정 테스트 |

---

## 7. 남아 있는 현장 확인 사항

- [ ] 실제 보드의 MPU-6050 풀스케일·DLPF/필터·ODR·출력 형식(레지스터 정수 vs 변환값)을 펌웨어 설정/로그로 확인
- [ ] 펌웨어 bias/offset/scale/축 회전 보정 여부와 설정 로그 확인
- [ ] 센서 실제 축 매핑·부호·착용 위치·고정 방향을 사진과 함께 기록
- [ ] 보드 `t_ms`의 기준(부팅 후 경과 등)과 관찰 시각 동기화 방법·오차 확인
- [ ] 동일 프로토콜을 다른 세션/다른 참여자에서도 반복해 한 세션 결과의 우연성 확인
- [ ] 보정용 기록과 최종 평가용 기록을 파일·record_id·원시 CSV로 분리
- [ ] 독립 정답(수동 접촉 횟수·구간 시각)으로 평가한 뒤에만 실측 정확도·F1을 보고

**현재 상태를 정확히 말하면:** 코드·양식·오프라인 평가 준비와 기존 예측 재현 검증은 완료됐지만, **새 독립 실측 파일로 평가한 현장 정확도·F1은 아직 없음(미산출)**이다. 합성 테스트 수치는 현장 성능이 아니다.
