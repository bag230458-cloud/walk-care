# v3 AI 분석 연동 인수인계 (웹·RAG·발표 세션용)

## 1. 이번 세션에서 연결한 것

- `server/app/analysis/trend.py`: MAD 기반 급락(2일 연속, 첫날 75% 조건) + CUSUM 기반 점진 하락(최근 14일 vs 앞 기준선) 순수 판정.
- `server/app/analysis/gait.py`: 개인 보행 특징(걸음 간격·변동·접지·뒤꿈치→발볼·좌우 접지 차이), 10초/30초 프로필 fit, 평소 대비 `normal/changed/unknown` 판정.
- `server/app/analysis/service.py`: `recompute()`(일별 지표 → 기준선 → 돌봄 필요도), `live_deviation()`, `train_profile()`, 프로필 저장/조회, 일별·시간대별·점수 조회, 프로필 학습 CLI(`learn.py`), 1분 재계산 작업(`jobs.py`).
- `server/app/analysis/router.py`: 아래 API. 기존 `/live` 응답 필드는 유지하고 `quality`, `reference_analysis`를 추가했다.
- `server/app/analysis/reference.py` + `model_worker.py`: 기존 CNN-LSTM을 **참고 전용**으로 호출하는 어댑터. 점수·RAG 근거로 사용하지 않는다.

## 2. CNN-LSTM 입력 호환성 확인

- 기존 모델:
  - `ml/models/dl/cnn_lstm.onnx`: 입력 `(batch, 12, 100)`, 왼발 6 + 오른발 6, 50Hz 2초, logits 2클래스(`standing`, `walking`). SIMUL 공개 데이터 학습.
  - `ml/experiments/right_foot/models/right_cnn_lstm.onnx`: 입력 `(batch, 6, 100)`, 오른발 6채널. SIMUL 학습.
- v3 수신 형식은 9열 `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]`의 **MPU-6050 원시 LSB**이므로 모델 입력과 단위·형태가 그대로 같지는 않다. 어댑터에서만 다음처럼 변환한다.
  - `accel_m_s2 = raw / 4096 * 9.80665` (중력 포함)
  - `gyro_rad_s = raw / 65.5 * pi / 180`
  - 50Hz 100샘플(2초)이 연속(간격 ≤30ms)이고 6 IMU 값이 모두 유효할 때만 추론한다. 결측/gap/2초 미만이면 추론하지 않고 `status: unavailable`과 사유를 반환한다.
  - 양발 100샘플이 40ms 이내로 정렬되면 12채널 모델, 오른발만 유효하면 오른발 6채널 모델, 왼발만 있으면 기존 단일 왼발 모델이 없어 `unavailable`이다. 축 회전·재샘플·보간은 하지 않는다.
- **참고 전용 표시:** `/live`의 `reference_analysis`에 항상 `reference_only: true`, `validated_for_recommendation: false`, `rag_eligible: false`, `note`가 붙는다. 실측 슬리퍼에 대한 정확도·F1은 검증되지 않았으며, 이 결과를 돌봄 필요도·RAG 추천·보호자 알림의 근거로 쓰지 않는다.
- 런타임: v3 서버 venv에는 `onnxruntime`이 없다. 참고 추론은 `V3_REFERENCE_MODEL_PYTHON`(기본: 저장소 루트 `.venv/bin/python`)로 워커를 실행하므로, 로컬 이 환경에서는 실제 추론되지만 Render 등 배포 환경에서는 해당 런타임과 `V3_LEGACY_MODEL_DIR`(기본 `ml/`)이 없으면 `status: unavailable`로 정직하게 표시된다. 모델 파일·가중치를 새로 학습하거나 교체하지 않았다.

## 3. 조회 API와 화면이 읽을 항목

| 메서드 | 경로 | 역할 | 주요 내용 |
|---|---|---|---|
| GET | `/api/v1/elders/{id}/live` | worker, admin | 기존 `hz, window_s, received_at, source, L, R, deviation` 유지 + `quality` + `reference_analysis` |
| GET | `/api/v1/elders/{id}/metrics/daily?from=&to=` | worker, admin | 28일 기본, 결측일 `no_data`, `baseline`, `change_date`, `source`, `data_reliability` |
| GET | `/api/v1/elders/{id}/metrics/hourly?date=` | worker, admin | 24시간 `steps`(결측 null) |
| GET | `/api/v1/elders/{id}/score` | worker, admin | `score, level, trend, change_date, components[{key,weight,points,evidence}], missing, weights_version, data_reliability` |
| GET | `/api/v1/elders/{id}/gait-profile?window_s=` | worker, admin | 저장된 10/30초 프로필 |
| PUT | `/api/v1/elders/{id}/gait-profile` | admin | 프로필 저장(동일 버전·창 409) |

- `quality` 핵심 필드: `status(ok/limited/stale/none/withdrawn/not_available)`, `sides.L/R.{connected,status,quality,issues,last_received_at,last_sample_at,last_seq,last_boot,recent,pressure_saturation,retransmission,out_of_order,reboot,sequence_gap,clock_anomaly,session_counts}`, `clock_sync(verified/status/reason/...)`, `bilateral`, `hold_reasons`, `measurement_validation.status="unvalidated"`, `recommendation_eligible=false`, `rag_eligible=false`.
- `bilateral`은 두 발 모두 최근 수신·샘플이 살아 있고, 유효 시계가 NTP이며, 최근 시계 이상이 없고, 마지막 샘플 시각 차이가 1초 이내일 때만 계산한다. 보드 `heel_strike→toe_off` 기반 heel 접지 시간 비교이며, 완료 걸음이 좌우 각각 2개 미만이면 `insufficient_steps`로 값은 null이다. 계산되더라도 `quality="limited"`, `recommendation_eligible=false`, `rag_eligible=false`다.
- `reference_analysis`가 `reference_only`여도 웹은 “모델 참고값(미검증)”으로만 별도 표시해야 하며 점수·추천 화면의 근거로 합치지 않는다.
- `deviation`: 저장된 10초 프로필이 없으면 `null`. 있으면 `{status, window_s, features[{key,label,unit,value,usual,z,out}], profile_version, reason}`. 현재/5초 전 두 10초 창에서 각각 2개 이상 묶음이 벗어날 때만 `changed`다.

## 4. 프로필 학습·일별 집계·활동 변화

- 10초/30초 프로필: `python -m app.analysis.learn --elder 9 --source slipper --window-s 10 --version v1 --start ... --end ... --save` (또는 PUT 프로필). 프로필은 같은 길이의 창끼리만 비교하며, 걸음 간격이 10초 4개/30초 10개 미만인 발은 특징을 만들지 않는다.
- 일별 지표: `minute_stats`·`step_cycles`에서 KST 날짜 경계로 계산한다. `wear_min`은 양발 합집합, `steps`는 한 발만 있으면 그 발 합 + `missing_reason.steps="one_side"`, 결측·부분 관측은 `partial_wear/partial_data`, 유효 기준은 `wear_min>=60`(demo-1). `still_max_min/night_still_min`은 `worn=true, steps=0, still_s>=50` 연속 분이다.
- 활동 변화: `trend.judge()`가 `forming/stable/sudden_drop/gradual_decline`과 `change_date`, 기준선 median/MAD, CUSUM을 반환한다. 기준선·점수는 `baselines`와 `care_scores`에 저장되고, `care_scores`는 실질 내용이 같으면 새 행을 추가하지 않는다.
- 돌봄 필요도: `activity 40 + stability 20 + welfare_gap 30 + environment 10`, 항목 반올림 후 합산, `demo-1`. 미확인 항목은 0으로 단정하지 않고 `components[].{min_points,max_points,confirmed}`, `score_range`, `score_confirmed`, `level_range`로 범위를 전달한다. **현재 공용 코드(다른 세션의 영역 기반 복지 공백 개편 포함)와 요구 기준의 차이:** 요구 기준은 B의 복지 공백 미확인 시 46~76점, 확인된 미충족 시에만 76점 확정이다. 현재 코드는 필요 영역 2개 중 1개 미충족·1개 미확인을 15~30점으로 계산하고, 시연 DB의 B 가상 일별 안정성 값이 기준선·감소일 모두 같아 안정성 0점이므로 실행 중 API는 **50~65점**을 반환한다. 요구 기준에 맞추려면 별도 DB 값 정렬(기준선 3.2/3.1/118 → 감소일 4.8/3.9/130)과 복지 공백 이력/영역 규칙 합의가 필요하다. 계산 결과는 하드코딩하지 않으며, 상세 원인·DB 전달 사항은 루트 `FINAL_VERIFICATION_HANDOFF.md` 2절에 있다.
- 가상 활동: `source="virtual"`은 일별 지표를 새로 계산하지 않고 들어 있는 일별 행으로 기준선·점수만 계산한다. `server/tools/seed_virtual_activity.py`는 가상 B 이력만 넣는 별도 도구이며 실측 `source`를 만들지 않는다.
- 공개 재생: 분석 계층(`process_batch`, `recompute`, 프로필)은 `source="replay"`를 slipper와 분리해 계산할 수 있게 준비했다. 다만 v3 공개 데이터 재생 제어/피더는 이 세션에서 구현하지 않았으므로 재생 UI·원본 파일 수집은 별도 작업이 필요하다.

## 5. RAG/추천으로 넘기는 값과 신뢰도

- 기존 추천 에이전트가 이미 읽는 경로를 그대로 채운다: `daily_metrics`(valid=true 최근 42일), `care_scores`(trend/change_date/score/level/evidence/missing), `baselines`(metric='steps'), `elders.virtual_history`.
- 자동 사건 연결은 `recompute()`에서 `cases.service.ensure_case(...)`를 호출하도록 준비했다(급락=`sudden_drop:{source}:{change_date}`, 점진=`gradual_decline:{source}:{월 첫날}`, 점수≥60=`threshold:{source}:{date}`). 현재 브랜치의 `cases.service.ensure_case`가 미구현 stub이면 예외를 삼키고 분석 저장은 유지한다. 다른 세션이 구현하면 별도 수정 없이 호출된다.
- 신뢰도 구분:
  - `valid=false`, `missing_reason`이 있는 날/지표는 판정·점수에서 제외한다. 활동·안정성·복지 공백 중 확인되지 않은 항목은 0점으로 단정하지 않고 `components[].{min_points,max_points,confirmed}`, `score_range`, `score_confirmed`, `level_range`로 범위를 전달한다.
  - `care_scores.score`/`level`은 모든 구성 항목이 확인되어 범위가 하나로 확정된 경우에만 숫자/등급이 들어가고, 미확인 범위가 있으면 `null`이다. RAG/웹은 `score_range`와 `score_confirmed`를 함께 읽어야 한다.
  - `reference_analysis`는 `validated_for_recommendation=false`, `rag_eligible=false`로 RAG 입력에서 제외한다.
  - `quality`가 `ok`여도 `measurement_validation.status="unvalidated"`이므로 실측 보행 수치를 위기 판단의 확정 근거로 쓰지 않는다.
  - 실측 slipper / replay / virtual은 `source`로 분리하며 서로 합치지 않는다.
- 자세 이상(`posture`)은 서 있는 자세 프로필과 현장 검증이 없어 이번 범위에서 `check_posture()`가 `None`을 반환한다. `no_motion`(무동작)은 펌웨어 `alert` 수신 시 기존 `_run_signals` 경로가 호출되며, `still_max_min`은 일별 지표에 계산된다.

## 6. 자동 삭제 안전장치

- `app/ingest/jobs.py`의 6시간 원문 정리는 이제 `processed_at IS NOT NULL`인 묶음만 삭제한다. 분석 미완료(`processed_at IS NULL`) 원문은 나이와 무관하게 보존한다. `ingest_receipts`는 계속 영구 보존해 TTL 후 재전송 중복도 막는다. 회귀 테스트: `test_unprocessed_raw_batches_are_not_deleted`.

## 7. 검증 상태

- `TEST_DATABASE_URL`를 격리 DB로 지정해 v3 서버 테스트 전체 **113 passed** (2026-12-19 최종 재실행, 다른 세션 추가 테스트 포함). 별도 격리 포트(8199)에서 `verify_ingest_e2e.py`로 실제 HTTP 정상 수신·중복·인증 실패·한쪽 수신·수신 중단 후 복구·1초 갱신 13개 항목 모두 통과했다. 실행 중 8101의 B 점수는 현재 DB·영역 기반 복지 공백 규칙 때문에 `50~65`로 반환되어 요구 기준 `46~76`과 불일치하며, 원인과 DB 전달 사항은 루트 `FINAL_VERIFICATION_HANDOFF.md` 2절에 있다.
- 핵심 신규 테스트: `tests/test_metrics.py`(MAD/CUSUM 표, 프로필 fit/judge, 10/30초 학습, 76/watch, 일별·시간대별 API, 한쪽/짧은 착용, 프로필 권한/충돌, live_deviation, 원문 정리, CNN-LSTM 입력 계약·워커), `tests/test_ingest.py`(수신 품질·양발 동기화·참고 모델).
- 실제 장기 slipper 데이터·왼발-오른발 동기화 실측·현장 라벨·ONNX 실측 정확도는 아직 없으므로 “실측 검증 완료”로 표기하지 않는다.

## 8. 남은 미검증/미구현

1. 실제 보드의 FSR 임계값·착용 판별·보행 이벤트와 영상/관찰 정답 대조(현재는 합성·공개 데이터 기반).
2. `check_posture()` 자세 이상 규칙(서 있는 자세 캘리브레이션·임계값 필요).
3. v3 공개 데이터 replay 피더/제어 API 및 SIMUL 원본→`process_batch(source='replay')` 적재 도구.
4. `cases.service.ensure_case`, 알림·보호자 요청 모듈은 다른 세션 구현 상태에 의존.
5. Render/Supabase 배포 시 reference worker용 `onnxruntime`·`V3_REFERENCE_MODEL_PYTHON`·`V3_LEGACY_MODEL_DIR` 준비 여부.
