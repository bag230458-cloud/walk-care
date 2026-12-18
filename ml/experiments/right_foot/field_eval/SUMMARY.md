# field_eval 한 페이지 요약

## 현재 상태
- **준비 완료 / 실측 검증 완료 아님:** 새 오른발 CSV+관찰 라벨을 받아 바로 평가할 수 있는 CLI·양식·테스트·고정 설정을 완성했다.
- 기존 모델·보고서·예측 CSV·원본 데이터·`app/`·`static/`·`web/`·발표 DB·`AI_RECORDS/`는 수정하지 않았다. 모델 재학습·선정·임계값 변경·축 회전·양발 편입 없음.
- 기존 실제 오른발 파일은 정답이 없어 **실측 정확도·F1 미산출(미검증)** 상태 그대로다.

## 정정 전후 핵심 숫자
| 항목 | 정정 전(기존 표/보고서) | 정정 후(CSV 재집계) |
|---|---|---|
| 공개 SIMUL 전체 창 | 3,773 “공통” | **3,776** (6ch 보류 7, 2ch 보류 8, 동시 보류 3) |
| 3,773의 정체 | 두 모델 공통 | **OR(둘 중 하나라도 판정) 3,773**; 실제 공통(AND)은 **3,764** |
| 공개 SIMUL 6ch own / AND Macro F1 | (혼재) | 0.976387 / 0.977888 |
| 공개 SIMUL 2ch own / AND Macro F1 | (혼재) | 0.978273 / 0.979025 |
| 실제 raw CNN-LSTM 확률 min/median/max | 0.570 / 0.942 / 1.0 | **0.564313 / 0.941522 / 0.991607** |
| 실제 raw CNN-LSTM 0.70 결과 | 47/0/21 | 47 walking / 0 standing / 21 hold (동일) |
| 실제 raw 1D-CNN argmax(보류 전) | 68 standing / 0 walking | **66 standing / 2 walking** (0.70 결과 55/0/13은 동일) |
| 실제 두 딥러닝 둘 다 판정/불일치(raw) | 34 / 34 | 34 / 34 (동일) |

- 공개 Simul 수치는 공개 데이터 검증이며, 실제 파일 수치는 정답 없는 예측 집계다. 실측 정확도·F1은 둘 다 아니다(공개 데이터 성능 vs 실측 미산출).

## 만든 것
- `evaluate_field.py`: 새 CSV·34열 기록표·관찰 라벨 파일로 오프라인 평가. 모델 3개(6ch CNN-LSTM, 2ch magnitude CNN-LSTM, 1D-CNN 역전 확인용) CPU 실행.
- `field_validation_final_evaluation_34col.csv`, `field_validation_calibration_34col.csv`: 34열 헤더 그대로, 모든 행 34열, 관찰 횟수 빈칸.
- `observation_labels_template.csv`: `action_expected`와 분리된 실제 관찰 결과·[start,end) ms·time_base·확정 플래그·보통/느린·오른발 접촉/양발 총걸음 별도 기록.
- `frozen_eval_config.json` + `results/model_hashes.json`: threshold 0.70, 전처리·창·라벨/전환 규칙과 모델/정규화 SHA-256 고정. 해시 불일치 시 평가 거절.
- `public_validation_correction.md/.json/.csv`: 3,776/3,773/3,764 원인 추적과 정정표.
- `results/reproduction_check.json`: 기존 처리 입력에서 세 모델을 실제 재실행해 라벨·확률 재현(6/6 조합, 라벨·hold 불일치 0, 최대 확률 차 ≤1e-6).
- `tests/test_field_eval.py`: 합성 테스트 24개.

## 실행 (새 파일이 생기면)
관찰 정답 포함:
```bash
.venv/bin/python ml/experiments/right_foot/field_eval/evaluate_field.py --sensor-csv /path/to/final.csv --records /path/to/final_34col.csv --observations /path/to/final_labels.csv --out-dir ml/experiments/right_foot/field_eval/results/final_run1
```
정답 파일이 없으면 `--observations`를 빼면 된다(정확도·F1 null; 품질·확률·모델 불일치만 출력).
보정/평가 중복 확인까지 하려면 `--calibration-records <cal_34col.csv> --calibration-sensor-csv <cal_raw.csv>`를 추가한다.

## 검증 결과 (실제 실행)
- `pytest -q ml/experiments/right_foot/field_eval/tests` → **24 passed** (합성·CLI·재현·정정 테스트; `results/test_run.txt`).
- `verify_reproduction.py` → `all_reproduced=true` (기존 processed windows 3모델×2변형; 원시 CSV 회귀 재현도 68창 일치).
- 기존 공개 예측 CSV 재집계: 3,776 / 보류 7·8·동시 3 / OR 3,773 / AND 3,764.

## 현장에서 아직 확인할 것
1. 펌웨어 MPU-6050 풀스케일(±8g/±500°/s인지), 필터, 출력 단위(레지스터 정수 여부), bias/offset/scale/축 회전 보정 여부.
2. 센서 장착 축·부호·위치·방향 사진/기록.
3. 보드 t_ms 기준과 관찰 시각 동기화 근거.
4. 서로 다른 세션·참여자에서의 반복 측정.
5. 독립 정답을 사용한 실제 평가 실행(그 전까지 실측 정확도·F1은 null/미산출).

## 주의
- 합성 테스트 수치와 공개 SIMUL 수치는 현장 성능이 아니다.
- 정확도·F1·검출률·지연은 **관찰 정답이 확인된 경우에만** 계산된다. 정답이 없으면 null과 사유만 남는다.
- 오른발 20걸음을 오른발 10회로 가정하지 않는다. 압력 ADC 포화값이나 예측 창 수를 정답·걸음 수로 쓰지 않는다.
- 1D-CNN은 역전 확인용이며 모델 선택·임계값 변경에 사용하지 않는다.
