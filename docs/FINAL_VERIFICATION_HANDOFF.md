# 최종 검증·인수인계 보고서 (2026-12-19 KST)

이 문서는 추가 모델 학습·기능 개발을 중단하고, 실행 중인 v3 백엔드와 기존 AI 분석 자산을 최종 점검한 결과다. 다른 세션의 프론트엔드·DB·RAG·아두이노·GPS 코드와 공용 서버는 수정·재기동하지 않았다. 민감정보(키·비밀번호·토큰)는 출력·기록하지 않았다.

## 1. 실행 중인 신규 백엔드 호출 확인 (`http://127.0.0.1:8101`, 읽기 전용)

- `GET /api/v1/health` → `200 {"ok": true, "db": true}`.
- `worker1` 로그인 → 200. 아래 업무 API는 모두 실제 실행 중 서버에 로그인해 GET으로 확인했다.

| 대상 | 경로 | 실제 응답 |
|---|---|---|
| 시연자 9 | `/elders/9/metrics/daily` | **200**, `source="slipper"`, 27일 항목, `baseline.status="forming"`, 결측일 `valid=false/no_data` |
| 시연자 9 | `/elders/9/metrics/hourly` | **200**, 24시간 항목, 데이터 없어 `steps=null` |
| 시연자 9 | `/elders/9/score` | **200**, `trend="forming"`, `score=null`, `score_range=null`, `missing=["stride_length"]` |
| 시연자 9 | `/elders/9/gait-profile?window_s=10` | **404 NOT_FOUND** — 저장된 프로필이 없는 정상 응답(시드에 프로필을 만들지 않은 상태) |
| 어르신 B | `/elders/2/metrics/daily` | **200**, `source="virtual"`, 28일, `baseline.steps=4000/ready`, `change_date=2026-12-18` |
| 어르신 B | `/elders/2/score` | **200**, `trend="sudden_drop"`, `score=null`, **`score_range={min:50,max:65}`**, 구성: 활동 35, 안정성 **0**, 복지 공백 **15~30**, 환경 0 |
| 시연자 9 | `/elders/9/live` | **200**, 키 `hz, window_s, received_at, source, L, R, deviation, quality, reference_analysis`; 센서 수신 0건이라 L/R null |
| 공통 | OpenAPI | `/metrics/daily`, `/metrics/hourly`, `/score`, `/gait-profile`, `/live` 경로 등록 확인 |

- 프로필 PUT/GET·역할(admin PUT, worker GET, guardian 403)·동일 버전 409는 격리 PostgreSQL 서버 테스트에서 확인했다(`tests/test_metrics.py::test_profile_put_get_roles_and_conflict`).
- 시연 DB의 9번 수신 데이터는 `gait_batches`·`step_cycles`·`minute_stats` 모두 0건이며, 프로필도 0건이다. 실제 보드 수신 전 상태를 유지했다.

## 2. 어르신 B 돌봄 필요도 점검 결과 — 현재 기준 미충족, DB/점수 세션 전달 필요

### 요구 기준과 실제 실행 결과

| 항목 | 요구 기준 | 실행 중 실제 | 판정 |
|---|---|---|---|
| 활동 변화 | 35점 | 35점 | 일치 |
| 보행 안정성 | 11점 | **0점** | 불일치 |
| 복지 공백(미확인) | 0~30점 | **15~30점** | 불일치 |
| 환경 위험 | 0점 | 0점 | 일치 |
| 최종 미확인 범위 | **46~76점** | **50~65점** | **불일치** |
| 복지 공백 확인된 미충족 | 76점 확정 | 현재 데이터로는 미확정 | DB/규칙 확인 필요 |

### 원인

1. **안정성 0점:** 시연 DB의 B 가상 일별 28일 기준선과 12/18·12/19 감소일의 `stance_diff_pct`, `stride_cv_pct`, `heel_to_ball_ms`가 모두 동일하다(현재 기준선 중앙값 5.0 / 4.0 / 150, 감소일도 같은 값). 요구 시나리오는 기준선 3.2 / 3.1 / 118 → 감소일 4.8 / 3.9 / 130으로 안정성 11점이 나와야 한다.
2. **복지 공백 15~30점:** 현재 실행 코드는 필요 영역 기반으로 복지 공백을 계산하며, B의 `virtual_history=[{"name":"급식·돌봄 지원","status":"unknown"}]`를 2개 필요 영역 중 1개 미충족·1개 미확인으로 해석해 15~30점을 반환한다. 요구 기준의 미확인 0~30점(또는 확인된 미충족 30점)과 다르다. 이는 실행 중 코드(다른 세션의 영역 기반 점수 개편)와 요구 기준의 차이이므로, DB만 바꿔 해결할지 점수 규칙을 맞출지 소유 세션 합의가 필요하다.
3. 실행 중 `care_scores` 최신 행(id=9)에는 이전 계산 결과(안정성 0 등)가 저장되어 있고, DB를 고친 뒤 `recompute`가 다시 실행되어야 새 점수 행이 생성된다.

### DB 담당 세션에 전달할 사항 (실행 중 DB는 수정하지 않음)

- B(`elder_id=2`, `source='virtual'`) 가상 28일 기준선(2026-11-20~2026-12-17)의 안정성 지표를 요구 시나리오 값으로 정렬: `stance_diff_pct=3.2`, `stride_cv_pct=3.1`, `heel_to_ball_ms=118`.
- 감소일 2026-12-18(1900걸음), 2026-12-19(1850걸음)의 안정성 지표를 `stance_diff_pct=4.8`, `stride_cv_pct=3.9`, `heel_to_ball_ms=130`으로 정렬.
- 복지 공백:
  - 실행 중 코드의 영역 기반 규칙을 유지할 경우, **확인된 미충족 76점**은 `virtual_history`에 미확인 항목이 없는 상태(현재 코드상 빈 목록이면 필요 2영역 모두 미충족으로 30점 확정)로 재계산해야 한다. **미확인 46~76점**을 원하면 미확인 항목이 현재 필요한 두 영역(일상생활·이동, 사회참여) 모두에 걸리도록 DB 예시를 조정하거나, 점수 규칙 소유 세션이 미확인 시 복지 공백 하한을 0으로 조정해야 한다. 현재의 `급식·돌봄 지원(unknown)`만으로는 코드가 15~30점을 계산한다.
- 데이터 수정 후 B의 `source='virtual'` 대상 날짜에 `analysis.service.recompute(conn, 2, date, 'virtual')`를 실행해 `baselines`·`care_scores` 새 행을 생성하고, 필요하면 기존 profile/case/recommendation과 분리된 상태를 확인한다.
- 기존 1900/1850 자동 탐지 성공으로 기록하지 말고, 예시 입력 표시(`evidence`/`missing_reason`·`weights_version` 등 DB 세션 규칙)를 유지한다.

## 3. CNN-LSTM 현재 실행 환경 추론 가능 여부

- 모델 파일 존재 확인:
  - `ml/models/dl/cnn_lstm.onnx`: 입력 `(batch, 12, 100)` (왼발 6 + 오른발 6, 50Hz 2초), 출력 logits 2클래스.
  - `ml/experiments/right_foot/models/right_cnn_lstm.onnx`: 입력 `(batch, 6, 100)` (오른발 6채널).
- 입력 호환: v3 9열 원시값 중 MPU-6050 LSB를 `accel=raw/4096*9.80665 m/s²(중력 포함)`, `gyro=raw/65.5*pi/180 rad/s`로 변환한다. 50Hz 100샘플이 연속(간격 ≤30ms)이고 IMU 6값이 모두 유효할 때만 추론한다. 양발이 40ms 이내 정렬되면 12채널, 오른발만 유효하면 6채널, 왼발만 있으면 기존 단일 왼발 모델이 없어 `unavailable`이다. 축 회전·보간·재샘플은 하지 않는다.
- **실제 추론 가능:** `app.analysis.reference._run_worker(DUAL_MODEL, "dual", zeros(12,100))` 실행 성공 — `standing=0.999846`, `walking=0.000154`, confidence 0.999846. 합성 2초 양발 `/live` 테스트에서도 `reference_analysis`가 `reference_only` 또는 `hold`로 반환되고 `validated_for_recommendation=false`, `rag_eligible=false`를 확인했다. 이는 런타임/형태 연결 확인이며 실제 사람 보행 정확도 검증이 아니다.
- **환경 제약:** v3 서버 venv에는 `onnxruntime`이 없다. 현재 어댑터는 저장소 루트 `.venv/bin/python`(onnxruntime 보유)으로 워커를 실행해 추론한다. Render 등 별도 배포 환경에서는 `onnxruntime`·`V3_REFERENCE_MODEL_PYTHON`·`V3_LEGACY_MODEL_DIR`(모델 파일 경로)이 없으면 `reference_analysis.status="unavailable"`로 정직하게 표시된다.
- CNN-LSTM 결과는 항상 참고용이며 돌봄 필요도·RAG 추천 근거로 사용하지 않는다.

## 4. 기존 학습 데이터·모델·성능·그래프·실측 분석 최종 요약

### 4.1 학습 데이터와 모델

- 학습: SIMUL 공개 IMU 데이터 75파일·32명, 80Hz→50Hz, 2초 100샘플·1초 이동, 보행/서기 2클래스(계단·엘리베이터 제외). 22/5/5 참여자 분할. Train 19,934 / Validation 3,697 / Test 4,725 윈도우.
- 모델: 12채널 CNN-LSTM·1D-CNN, 6채널 오른발 전용 CNN-LSTM·1D-CNN, 로지스틱 회귀·XGBoost 등. 모델·학습 데이터·성능 파일은 이번 세션에서 수정·재학습하지 않았다.
- 대표 성능(공개 SIMUL Test, 정답 라벨 있음):
  - 12채널 CNN-LSTM: Macro F1 **0.999694**, Accuracy 0.999788.
  - 12채널 1D-CNN: Macro F1 0.999694.
  - 로지스틱 회귀(선택 36특징): Macro F1 0.998467.
  - 오른발 6채널 CNN-LSTM: Macro F1 **0.998774**, Accuracy 0.999153.
- 해석 한계: SIMUL은 실제 슬리퍼·어르신 데이터가 아니며, 단순 각속도 크기 임계값도 높은 성능을 내는 과제 용이성, 전환 구간 성능 하락, 계단/엘리베이터 고신뢰 오분류, 1D-CNN/CNN-LSTM Group 5-Fold 미실시 등의 한계가 기존 보고서에 기록되어 있다. 실측 슬리퍼 정답 라벨은 없어 실측 정확도·F1은 산출하지 않았다.

### 4.2 보행 균형·안정성 독립 분석

- 실제 오른발 처리 데이터 1개(3,450샘플, 68.98초): heel 포화 46.64%, ball 포화 74.55%; 힘 보정·양발·독립 정답 없음.
- 접촉/자이로 분석: heel 보행 접촉 58개, ball 22개(탐색적). 기존 heel-ball 18쌍 중 다음 heel이 먼저 시작한 4쌍을 제거하고 같은 주기 4쌍을 재연결해 유효 18쌍(지연 평균 226.7ms, 중앙값 120ms)으로 보정. 0.5초 결측이 접촉 시간을 600ms로 부풀리지 않도록 gap/결측 인접 이벤트·간격·자기상관을 제외하는 기준을 적용했다.
- 품질 게이트: 실제 데이터는 모든 지표 `limited/unavailable/blocked`, RAG 허용 그룹 **0개**. 0.5초 gap·NaN·교차주기 결합·양발 비동기/한쪽 누락을 회귀 테스트로 확인했다.
- 지지 기준: heel-only와 heel/ball 두 관측 지점 기반 지지를 분리했고, 두 지점으로 발 전체 접지를 관측했다고 주장하지 않는다. 실제 데이터는 왼발 부재로 양발 지표 null.
- 산출물: `ml/experiments/balance_stability/BALANCE_ANALYSIS_REPORT.md`, `outputs/right_foot_balance_analysis.json`·`right_foot_balance_summary.json`, 비교 `outputs/validation_change_comparison.json`, 오른발 그래프 5종 `outputs/figures_balance/01~05*.png`, 수집 계획 `DATA_COLLECTION_PLAN.md`.
- 관련 테스트: `ml/experiments/balance_stability/tests` **20 passed** (재실행 확인).

### 4.3 v3 분석 연동 및 검증

- 구현: MAD/CUSUM(최대 28유효일 기준선), 10초/30초 프로필, 실시간 deviation, 일별/시간별 지표, 40/20/30/10 돌봄 필요도, 활동 감소 시 `ensure_case` 호출 준비, 원문 6시간 정리 시 미처리(`processed_at IS NULL`) 보존, 참고 CNN-LSTM 어댑터.
- 테스트: 격리 PostgreSQL에서 v3 서버 전체 **113 passed** (다른 세션 추가 테스트 포함, 2026-12-19 재실행), `compileall` 성공. 격리 포트 실제 HTTP 수신→`/live` E2E 13개 항목 통과(정상·중복·인증 실패·한쪽 수신·수신 중단 후 복구·1초 갱신).
- 기존 v3 웹·RAG·GPS·아두이노·DB 파일은 이번 최종 검증에서 수정하지 않았다.

## 5. 그래프·결과 파일 위치

- `ml/figures/` — SIMUL ML/DL·일반화 실험 그래프.
- `ml/experiments/figures/` — Group CV·LOSO·윈도우·강건성·연속·미학습 행동 그래프.
- `ml/experiments/right_foot/figures/` — 오른발 실측·모델 비교 그래프.
- `ml/experiments/pmdata/figures/` — PMData 활동 변화 실험 그래프.
- `ml/experiments/balance_stability/outputs/figures_balance/` — 압력·접촉, 페어링·보행, 자이로, 양발·센서 위치/포화, RAG 품질 게이트 한글 그래프 5종.
- `telescopefish-backend-v3/server/app/analysis/HANDOFF.md` — 웹/RAG 연동용 필드·품질 규칙.
- `telescopefish-backend-v3/server/app/ingest/HANDOFF.md` — 센서 수신·`/live` 계약.

## 6. 최종 한계 및 미검증

- 실제 보드 연결·FSR 현장 보정·50Hz 실기기 수신·실제 사람 보행 라벨은 미검증(현재 9번 실측 수신 0건).
- CNN-LSTM은 공개 SIMUL 기반 참고 추론이며 실측 슬리퍼 정확도가 아니다. Render 배포 시 onnxruntime·모델 경로 별도 준비 필요.
- 자세 이상(`check_posture`) 규칙은 서 있는 자세 프로필·검증 부재로 미구현(None), 공개 데이터 replay 피더도 이번 범위에서 구현하지 않았다.
- B의 돌봄 필요도는 현재 실행 결과가 요구 기준 46~76과 불일치(50~65)하며 원인·DB 전달 사항은 2절에 정리했다. 점수 규칙을 임의로 고정하거나 DB를 직접 변경하지 않았다.
