# PROGRESS

## 우리 진행 (2026-12-18)
- 2D·추가 검증 결과 보존 확인: 기존 모델/`ml/evaluation`/`ml/experiments` 학습·검증 산출물 및 2D 그래프 미수정.
- 2E 연속 추가 검증: 동일 테스트 참여자 14파일 causal 4,859윈도우에서 LR/XGBoost/1D-CNN/CNN-LSTM 비교. CNN-LSTM 전체 Macro F1 0.9724·전환 0.6089·짧은 보행 0.7078·지연 1.34/1.33초·보류 0.37%로 우수, XGBoost 0.9660·0.5286·0.6247·1.46/1.61초, 1D-CNN 0.9668·0.5063·0.6247·1.55/1.58초, LR 0.9691·0.5297·0.6508·1.48/1.66초.
- 모델 선정/앙상블: 검증 0.70 기준 CNN-LSTM Macro F1 1.0(보류 0.027%)·LR 0.999593으로 CNN-LSTM을 활성 모델로 선정(기존 LR 유지). Soft Voting 최적(0.9 CNN-LSTM+0.1 1D-CNN)은 CNN-LSTM 단일과 동일해 미적용.
- 전환 개선 실험: 1초 보조 LR이 전체 0.9817·전환 0.7661·짧은 보행 0.8533·지연 1.06/1.01초로 가장 우수했으나 정적 검증 Macro F1 0.9961로 2초 CNN-LSTM(0.9996)보다 낮아 다음 후보로 보류. 움직임 변화 보류는 효과 없음, 압력 결합은 SIMUL 미실시(합성 시뮬레이터로 별도 확인).
- 서버 연동: `app/model_runtime.py`(활성 CNN-LSTM ONNX 1회 로드·나머지 지연 로딩), `app/xgb_worker.py`(PyTorch/OpenMP 충돌 방지용 XGBoost 별도 프로세스, KMP_DUPLICATE_LIB_OK 미사용), `app/realtime.py` IMU 2초 12채널 `extract_imu_features`+`ModelRunner.predict_imu`/ONNX 연결, 4모델 비교·모델/규칙 불일치·보정 미완료·연결/착용/측정 중단 보류, 이전 예측 제거.
- 보정/재생/화면: `app/calibration.py`·`/api/sensor/calibrations` 보정 입력/검증/운영자 표시(실측 보정 완료 표시는 실제 제출 시에만), `app/replay.py`·`/api/replay/*` SIMUL causal 실시간 재생 제어, 시뮬레이터 물리 단위(m/s²·rad/s) 전환, 어르신/보호자/운영자 1초 자동 갱신·모델 비교표·압력/IMU 그래프·상태 이력.
- 실제 브라우저 검증: `ml/experiments/e2e/verify_ui.py` 로컬 Playwright로 sw_kim/elder_b/guardian_b 3세션 검증 완료. 재생 시작 후 모델 추론·자동 갱신·4모델 비교·세 화면 상태 일치·연결 끊김 및 재연결·상담 초안 유지 모두 통과. API `/api/realtime` 평균 4.69ms, CNN-LSTM 추론 0.115ms, 1D-CNN 0.141ms, LR 0.019ms, XGBoost 0.497ms.
- 스크린샷: `ml/reports/screenshots/{operator_dashboard_replay,operator_replay_controls,operator_realtime_models,elder_realtime,guardian_realtime,operator_connection_lost,operator_reconnected,operator_consultation_draft_preserved}.png`, 검증 JSON `ui_verification.json`.
- 서버 확인: `.venv/bin/python -m app.server`로 실서버 기동, 공개 SIMUL 참여자 7 파일 재생·모델 추론·세션/권한/보정/재생 API 및 UI 검증 완료.
- 변경 파일: `app/model_runtime.py`, `app/xgb_worker.py`, `app/calibration.py`, `app/replay.py`, `app/realtime.py`, `app/service.py`, `app/server.py`, `app/database.py`, `app/imu_preprocess.py`(기존 유지), `simulator.py`, `static/app.js`, `static/styles.css`, `tests/test_2e_realtime_model.py`, `ml/training/export_xgb_imu_v1.py`, `ml/experiments/continuous/{continuous_model_comparison,transition_improvements}.py`, `ml/experiments/e2e/verify_ui.py`, `ml/reports/2e_realtime_report.md`, `CONTRACT.md`, `PROGRESS.md`.
- 실제 결과: 전체 `82 passed` (기존 78 + 2E 4, Playwright 로컬 UI 검증 통과). 인수인계 문서 `HANDOFF.md` 작성 완료, 검증용 서버 프로세스 종료 상태. 다음: 2F 실제 아두이노/1초 보조모델 검증 지시 대기.

## 2F 사전 연동 (2026-12-18)
- 하드웨어 확정 반영: 발당 ESP32-C3 Super Mini 1·MPU-6050 1·FSR402 2(뒤꿈치·엄지 발볼), 총 2보드·2 IMU·4 FSR. 좌우 독립 부팅·순번(`device_id`,`boot_id`,`seq`)과 ADC1 FSR·MPU 12채널·4채널 압력 구조를 계약·문서에 반영.
- 보정: `transform_packet_rows`로 `mpu6050_lsb`(레지스터 정수, 범위 필수)/`mpu6050_raw`(g·deg/s)/`common` 구분, 좌우 IMU 보정·압력 ADC 뒤꿈치/발볼 독립 보정, 펌웨어 보정 시 중복 생략. ADC 기준값 누락·동일 시 압력 0 정상 처리 금지→보정 미완료·측정 불충분 보류. 시뮬레이터/SIMUL 재생은 보정 미적용.
- 증분 처리: `app/sensor_incremental.py`·`sensor_session_state`로 전체 패킷 재평가 제거, 테일 재처리·역순/보정변경 시 전체 재구성·재시작 지속·전체 재계산 패리티 확인. 900초 가속 시뮬레이션 증분 평균 14.89ms(12~16ms 유지) vs 전체 기준 240초 평균 115.04ms(마지막 구간 231.8ms).
- 보행 특징: `app/gait_features.py`로 좌우 걸음 수·접지 시간·걸음 간격/변동성·뒤꿈치→발볼 이동 시간·접지 비대칭·정지 시간·분별 활동량을 `gait_features`에 제공.
- 1초 보조 LR 검증 참여자 연속 검증: 공통 Macro F1 CNN-LSTM 0.9772·1초 LR 0.9810·전환보조 0.9792, 전환 68/68 모두, 짧은 보행 CNN-LSTM 30/55 vs 1초 LR/보조 43/55, 지연 1.394→1.129초. 실기기 검증 전이므로 CNN-LSTM 활성 유지, 2F 후보 보류.
- 브라우저 검증: 프론트 수정 없이 기존 DOM+API 기반으로 `verify_ui.py` 보완, `ok=true` 10개 필수 체크 통과. API POST 평균 6.14ms/처리 6.05ms/GET 5.96ms, 수신→DOM 운영자 792.6ms·어르신 166.7ms·보호자 538.6ms(1초 polling 포함).
- 문서/테스트: `API_SPEC.md`, `ARDUINO_INTEGRATION.md`, `ml/reports/2f_prep_report.md` 작성, `tests/test_2f_prep.py` 6개 추가, 전체 `88 passed`. 실제 아두이노·FSR·MPU 배선/실측 보정/현장 성능은 미실시.

## 3단계 개인별 기준선·활동 변화 분석 + FSR 포화 (2026-12-18)
- 기기 등록 버그: `get_engine_result`·`_series_observation_rows`의 `device_pairs ORDER BY id LIMIT 1` 제거, 가상 시리즈를 `DEMO-PAIR-{id}`·`virtual_demo_30d`·`daily_steps_kst_0000_2400` 고정 조회. 새 `ARD-PAIR-B`/`AAA-PAIR-B` 등록 후에도 B 30일·1550걸음 유지 회귀 테스트 통과.
- 다지표 기준선: `app/baseline.py` 추가(기존 `activity.py` MAD/CUSUM·동결·회복 유지). 일일 걸음·활동/정지 시간·양발 번갈아 걸음 간격/CV·같은 발 접촉 간격/CV(별도)·좌우 접지 시간/비대칭·뒤꿈치→발볼 시간·시간대별 활동량을 직전 28 유효일 기준으로 계산, 미측정 지표는 unconfirmed/null. 결과 상태 8종 매핑, 시연/실측 임계값 분리.
- 실시간→일별 연결: `sensor_session_daily`·KST 날짜 스냅샷·동일 참여자/기기쌍/출처/scope 세션 합산, KST 자정 분할·중복 패킷·재시작 처리. 일별 유효 기준 환경변수화(기본 미설정→실측 valid 금지), 실제 0걸음과 누락 구분. 가상/시뮬레이터/실측/공개 재생 출처 분리.
- API: 역할 권한 기반 `GET /api/participants/{id}/{baseline,daily,trends,gait-stability,anomalies,observation-status}` 추가. `API_SPEC.md`에 요청·응답·필드·단위·결측·권한 문서화. 프론트엔드 파일 미수정.
- FSR402: 0~4095 ADC 검증(0·4095 유효, 범위 밖 400), kgf 환산 금지, 4센서 독립 포화 방향·지속 시간·비율·원시값 분포(`pressure_sensors`). 단발 포화는 brief_saturation, 장시간/반복은 saturation_suspected로 접촉·해제 신뢰 불가 시 해당 압력 지표 null·rule_available=false·model_rule 비교 불가. IMU CNN-LSTM은 독립 추론 유지.
- 산출물: `ml/experiments/stage3/make_stage3_figures.py`·`stage3_scenarios.json`, `ml/figures/stage3/01..06*.png`(가상 시연 자료 명시), `ml/reports/stage3_baseline_report.md`. 테스트 `tests/test_3_stage3_extensions.py` 7개 + `tests/test_3_pressure_saturation.py` 8개 추가, 전체 **103 passed**.

## 포화 복구·일별 정합성·가상 낙상 시연 (2026-12-18)
- 포화 복구: `pressure_quality`에서 현재 상태(현재 포화 지속, 최근 10초 비율, 정상 복구 시간·접촉 해제)와 세션 이력(최대 포화, 누적 횟수/비율)을 분리. 장시간/반복 포화 후 기본 3초 정상 관측+접촉 해제 시 `recovered`로 복귀하고 새 걸음부터 재집계. 기준은 `WALKCARE_PRESSURE_*` 환경변수·`demo_unvalidated` 명시.
- 일별 정합성: 포화·복구 중 창을 `_process_window`에서 측정 불충분으로 분리해 분별·시간별·일별·기준선에서 제외. 정상 구간만 보존, 전체 포화일은 valid_seconds=0→insufficient·steps null, 부분 포화일은 정상 구간만 반영하며 `pressure_unreliable_seconds` 노출. 실시간/일별 동일 상태, IMU 모델 독립 유지.
- 가상 낙상 시연: `fall_events`·`fall_event_history` 신규, `simulated_fall`·`demo_only=true`, 상태 9종·본인 도움 시 보호자 생략 즉시 인계·타이머(환경변수, demo 기준)·보호자 없음/철회 처리·중복/늦은 응답/재시작·reset. 기존 B 상담/1550걸음/활동 판정과 분리. 신규 API 10종 + `/api/realtime.fall_event` + `fall_demo.py` CLI. 프론트엔드·모델·학습 결과 미수정.
- 낙상 동시성 수정: `/api/realtime`의 `_fall_realtime_event()`를 별도 `BEGIN IMMEDIATE` 트랜잭션으로 분리하고 `_fall_advance_timeouts()`·`_fall_handoff_to_sw()`·응답 전이에 조건부 UPDATE + rowcount 검사를 적용해 상태·이력·알림을 원자적으로 1회만 저장. 본인 응답 vs 타이머 만료 동시 요청도 직렬화. 회귀 테스트 2개(3계정 동시 polling 10회 반복, 응답/만료 경합 10회) 추가, 전체 **116 passed**.

## 팀원 CSV/9칸 samples 형식 검증·dry-run (2026-12-18)
- `app/sensor_csv.py` 추가: UTF-8 BOM/# 주석 CSV를 t_ms 기준으로 병합(행 번호 대응 금지), 빈칸/0 구분, 중복·역순·한쪽만 있는 시각·IMU/FSR 결측 각각 보고, 9칸 sample↔11칸 v1 명시 변환, 1초 묶음 rel_ms 변환, t0_ms 임의 생성 금지.
- 합성 예시 검증: 두 파일 150행·0~2980ms·20ms 간격, 1초 묶음 49/50/50, 첫 행 `[0,5,2,null,null,130,-49,4026,-13,14,-7]`, 740ms IMU 6축 결측+FSR 5·7 보존, 단위 `/4096×9.80665`·`/65.5×π/180` 1회 변환, 발볼 680ms 하강·각속도 720ms 0.5rad/s 초과(40ms 차) 진단. 규칙·문턱값 변경 없음, 실측/발표 DB/모델/프론트 미변경.
- 임시 DB 결측 검증: 49+50행 2초 창 미완성→추론 보류, 이후 정상 샘플 100개 확보→정상 추론 복귀. 오른발 없어 CNN-LSTM 양발/비대칭/30초 분석 미실시.
- CLI: `csv_dry_run.py --imu ... --fsr ... --side left` (오프라인). 테스트 `tests/test_csv_conversion.py` 6개 추가, 전체 **122 passed**.
- 2초 IMU 창 완전성: `_grid_side()`·`_build_imu_window()`를 공통 최근 2초 50Hz 100슬롯(20ms) 격자 검사로 변경. 이전 샘플 100개 채우기 방지, 중간 결측·중복 시각·미할당·누락 슬롯 보고, ±8ms 지터만 허용, 불완전 창 추론 보류·정상 2초 확보 시 자동 복구·재시작 유지. 회귀 테스트 7개 추가, 전체 **129 passed**.
- 비동기 좌우 패킷·고정 시간축: `_build_imu_window()` 격자를 최신 샘플이 아닌 공통 패킷 t0+980ms(2초 100슬롯)에 고정해 양발 마지막/첫 샘플 동시 누락 시 이전 샘플로 채우지 않도록 수정. ±8ms 지터 허용·±9ms 보류, 실제 측정 시각 보존. 좌우 t0 불일치 시 pending(대기 방향/마감, 새 추론 없음, 이전 정상 예측 `previous_prediction`+마지막 측정 시각 보존), 양발 도착 시 구간당 1회 추론(캐시로 중복 추론 방지), `WALKCARE_REALTIME_PEER_WAIT_MS` 초과 시 측정 불충분·연결 끊김과 구분. 회귀 테스트 9개 추가, 전체 **138 passed**.

## 3A PMData 장기 활동량·이상 탐지 검증 (2026-12-18)
- 데이터: PMData 공식 설명·CC BY 4.0 확인 후 OSF에서 16명 Fitbit `steps.json`만 다운로드(사진·설문·타 파일 미다운로드; `ml/data/raw/pmdata/`, 약 75MB). `ml/experiments/pmdata_download.py`.
- EDA/전처리: 16명·달력 2,297일, 분석 기준(관측 360분 이상·중복 충돌 없음) 유효일 2,004일·결측 119일·불충분 174일·제외 293일. 실제 0 보존·누락 0 채움 없음, 동일값 중복 626행 제거, p01 2020-03-29 충돌일 제외. 유효일 걸음 평균 11,936·중앙값 11,681·SD 5,980·MAD 4,124. 코드 `ml/experiments/pmdata/eda_pmdata.py`, 결과 `processed/`, `results/`, 그래프 01~04.
- 기준선/시나리오: 기존 `app/activity.py`·`app/baseline.py` 무수정, 시간순 28일 기준·미래 누수 없음 테스트. 16명 모두 사전 고정 규칙(사전 유효일 28+ 및 7일 연속 유효+8일 관찰)으로 시작일 선택, 원본/인위 주입 분리. 9개 시나리오(원본, 20/40/60/80% 급감, 7일 점진 60%, 하루 급감 회복, 2일 결측, 실제 0) 및 MAD Z/CUSUM/결합 비교. `run_scenarios.py`, `results/scenario_*`, `algorithm_performance_summary.csv`, `per_participant_detection.csv`.
- 주요 결과(7일 이내): 60% 급감 결합/CUSUM 15/16(93.8%, 평균 2.73일), 80% 16/16(100%, 1.94일), 40% 10/16(62.5%), 20% 4/16(25.0%), 점진 60% 9/16(56.3%); MAD Z 단독은 1~4/16. 원본 대조 경보 2/16(p03·p13) 별도 분리, 2일 결측 활동 경보 0/16·device_check 16/16, 실제 0 당일 경보 0/16·유효 16/16.
- 산출물: 그래프 01~08(`ml/experiments/pmdata/figures/`), 보고서 `ml/reports/pmdata_report.md`, 테스트 `tests/test_3a_pmdata.py` 4개 추가, 전체 **142 passed**. 기존 모델·서비스·DB·프론트 미수정.

## 효자신 웹 화면 구축 (2026-12-19)
- 브랜드/화면: 서비스명 **효자신 — 신기만 하면 안부를 챙기는 효자**. 기존 `static/` 데모 화면을 역할별 서비스 화면으로 전면 교체(백엔드 `app/`·모델 `ml/models/`·DB 스키마/데이터는 미수정). 외부 CDN·폰트·API 없음.
- 파일: `static/index.html`, `static/styles.css`, `static/app.js`(부트스트랩·해시 라우터·1초 `/api/realtime` polling·복지사 실시간 패널·재생 패널), `static/js/{core,charts,login,elder,guardian,worker}.js`.
- 어르신 화면(`#/elder`): 큰 글씨·큰 버튼 모바일 화면. 실시간 현재 상태·슬리퍼 연결·세션 걸음·AI 분석, 오늘 걸음 수와 평소 비교, 안부 확인 응답(괜찮아요/도움이 필요해요), 도움 요청, 가상 낙상 의심 안부 확인 카드.
- 보호자 화면(`#/guardian`): 실시간 상태, 최근 활동 상태·평소 대비, 안부 확인 요청 응답(괜찮아요/걱정돼요·복지사 확인 요청/공유 중단), 처리 상태 스테퍼(복지사 상태 변경 시 실시간 자동 갱신), 가상 낙상 보호자 확인 카드.
- 복지사 화면(`#/worker`, PC 우선): 대상자 현황(요약 지표·먼저 연락할 대상자 우선순위와 근거·알림), 대상자 상세 6탭(활동·기준선/보행 안정성/이상 탐지/실시간 센서/보호자 응답·상담/복지서비스), 실시간 센서·재생 페이지, 가상 낙상 시연 페이지.
- 실시간 연동: 1초 polling으로 세 화면 동기화, 입력 중 초안 보존. 센서 시뮬레이터(`simulator.py`)와 SIMUL 공개 재생을 UI에서 제어·확인. 출처 배지(가상 일별/센서 시뮬레이터/실제 슬리퍼/공개 재생)와 미측정·0 구분, 결측일 빗금 표시. 모델 4종 비교표·압력/가속도/각속도 그래프.
- 상담·복지 흐름: 보호자 응답 → 복지사 응답 확인 → 상담 저장(v1)·수정 이력 → 재연락 예약 → 복지서비스 3단계 검색·추천 근거 확인·상담 근거 연결. 시연용 상태 변경 이벤트(보호자 부재·공유 만료·철회·가상 고위험) 제공.
- 가상 낙상 시연: 발생 → 본인 확인(괜찮음/도움 요청/무응답) → 보호자 확인 → 복지사 인계 → 접수 → 처리 완료 → 다음 시연 준비. 모든 화면에 “가상 시연·실제 낙상 감지 아님” 표시.
- 문서: `WEB_GUIDE.md`, `README.md` 갱신. 검증 스크립트 `ml/experiments/e2e/verify_hyojasin_web.py`(임시 DB 서버 자동 기동 + Playwright, 스크린샷·결과 `ml/reports/screenshots/hyojasin/`).
- 검증: 기존 `pytest -q` **142 passed** 유지. 웹 E2E **54/54 통과, JS 오류 0건**(세 역할 로그인, 시뮬레이터 실시간 반영·연결 끊김, 공개 재생·세 화면 동기화, 모델 비교표 4개·그래프 3종, 보호자→복지사→상담→재연락→복지 근거 연결, 어르신 안부·도움 요청, 낙상 시연 3경로, 센서 출처 전환, 모바일 가로 넘침 0px).

## 효자신 웹 UI/UX 전면 개선 (2026-12-19, v2)
- 백업: 기존 `static/` 전체를 `backup/static_20261219_before_redesign/`에, 기존 검증 스크립트를 `backup/verify_hyojasin_web_before_redesign.py`에 보존. 변경 전 스크린샷 `ml/reports/screenshots/hyojasin/before/`, 변경 후 `.../after/`, 비교 페이지 `.../compare.html`.
- 디자인: 크림 배경·짙은 녹색 사이드바 → 화이트/옅은 민트 배경 + 청록색(`#0E9F8E`) 메인 + 짙은 네이비 본문 + 주황(주의)/빨강(긴급). Pretendard 계열 폰트 스택, 둥근 모서리, 라인 아이콘, 최소 그림자, 차트 드로잉·막대 성장·센서 펄스 애니메이션. 로고는 청록 둥근 사각형 안 흰 발자국 두 개.
- 시작/로그인: 로고·서비스명·소개 문구·역할 3개(아이콘+설명)·하단 시연 계정 영역. PC 중앙 카드, 모바일 앱 형태.
- 어르신(`#/elder`): 인사말 → 오늘 걸음 수(76px, 평소 비교 막대) → 지금 어떠세요?(2열 3행: 괜찮아요/몸이 아파요/밥을 못 먹었어요/잠을 못 잤어요/적적해요/병원에 가야 해요) → 하단 고정 긴급 도움 요청(확인 모달). 괜찮아요는 `ok`, 나머지는 서버가 지원하는 `need_help`+메시지로 저장(임의 응답 유형 생성 없음). 안부 확인 요청·가상 낙상 이벤트는 최상단 우선 카드. 정상 연결 시 연결 정보 숨김, 문제 시만 안내. 기술 정보 제거. 390×844 스크롤 없음.
- 보호자(`#/guardian`): 최대 480px 중앙 앱. 안부 요청 카드 최상단, 프로필, 큰 문장 안부 상태(“평소보다 활동이 줄었어요” 등), 평소 대비 활동 변화, 마지막 활동 기록, 담당 복지사 전달·진행 단계(완료/진행/생략 구분), 보낸 응답. 백엔드 허용 선택지(`ok`/`request_review`/`decline_sharing`)와 정확히 연결. 낙상 보호자 확인은 서버 남은 시간 크게 표시. 그래프·원시값·모델·필요도·상담 원문 미노출.
- 복지사(`#/worker`): 밝은 사이드바 내비게이션(오늘/보행 추이/케이스 + 시연 관리: 실시간 AI 분석/가상 낙상 시연).
  - 오늘: 핵심 지표 3개(확인 필요/답변 기다리는 중/수집 끊김), 검색·필터(전체/확인 필요/활동량 감소/기기 확인), 한 줄 대상자 행(프로필·상태·오늘 걸음·평소 대비·7일 미니 추이·이해하기 쉬운 사유·케이스 열기/상세 보기). 1440×900 스크롤 없음, 수식 미노출.
  - 보행 추이: 7일/28일, 대상자별 평소·현재 걸음·감소율·추이 그래프, 급격/점진 감소 구분, 신호 시점·결측 빗금(0 미표시).
  - 케이스: 목록 + 6단계 작업 화면(왜 연락해야 하는지 → 보호자 응답 확인 → 희망 지원 → 복지서비스 검색·상세보기·근거 연결 → 상담 저장 → 재연락 등록). 실시간 갱신 중 입력 초안 보존, 상태 변경 시 배너.
  - 개인별 상세: 요약(가장 먼저 확인할 내용·오늘/평소 비교·감소율·최근 활동량 그래프·보행 안정성·보호자 응답·돌봄 필요도 근거·최근 상담)과 상세 분석(기준선 지표·이상 탐지 Z/d/S·안정성 상세·실시간 원시 데이터·재생) 분리.
  - 실시간 AI 분석: 좌우 발바닥 SVG(뒤꿈치·발볼 실제 센서 4곳, 최근 측정값 기준), 현재 상태·누적 걸음·가속도/각속도 그래프·AI 예측·확신도, 모델별 비교·기술 정보는 접기. 공개 재생 중 “압력 측정 불가” 명시.
  - 가상 낙상 시연: 발생·접수·완료·직접 인계·초기화, 실제 이력에 따른 완료/진행/생략 단계 표시.
- 실시간/호환: 1초 polling, 초안 보존, 이전 해시 주소(`?tab=case|welfare|realtime|activity…`) 호환 리다이렉트, 재생 상태 polling 역전 방지(statusSeq).
- 검증: `pytest -q` 142 passed 유지. `ml/experiments/e2e/verify_hyojasin_web.py` v2 — 360/390/768/1280/1440 뷰포트, 130개 검사 전부 통과(JS 오류 0), 스크린샷 `ml/reports/screenshots/hyojasin/after/`. 추가 검증: 세 역할 실시간 상태 일치, 상담 내용 재로그인 후 복원, 실시간 polling 중 입력 초안 유지, 낙상 의심 이벤트 실제 처리 단계(완료/생략) 및 복지사 바로 인계 시 보호자 단계 생략 표시.

## 어르신 상태·긴급 요청 분리, v3 연동 분석, 안전성 검증 (2026-12-19)
- 어르신 화면(`static/js/elder.js`, `static/styles.css`): 일반 상태 5종(몸이 아파요·밥을 못 먹었어요·잠을 못 잤어요·적적해요·병원에 가야 해요)은 하단 확인 시트(“도움을 요청할까요?”, 취소 기본 포커스)에서 확인한 경우에만 `need_help`+메시지로 전달하고 취소 시 아무것도 전송하지 않음. 괜찮아요는 확인 없이 `ok` 기록(인계 없음). 긴급 도움 요청은 확인 시트(119 신고 아님 안내) 후 `help-request`. 같은 요청 10초 중복 차단, 처리 중 버튼 비활성화, 전달 완료 카드(제목·배지·시각) 표시, 하단 119 안내 문구 추가. 390×844 스크롤 없음 유지.
- 보호자 화면(`static/js/guardian.js`): 공유 중단(`decline_sharing`) 후 403을 오류 토스트 대신 “공유가 중단됐어요” 상태로 처리하고 요청 카드 제거·진행 카드 갱신.
- 문서: `BACKEND_IMPROVEMENTS.md`(현재 데모 백엔드 한계, v3 `POST /me/reports`·`elder_reports`·`sos` 설계와 정합성, 최소 개선안·수용 기준), `INTEGRATION_ANALYSIS_TELESCOPEFISH_V3.md`(로그인·권한·대상자 조회·실시간 센서·보행 분석·안부 확인·긴급 도움·복지 추천·상담·알림 10개 기준 호환성 분석, v3 구현 현황, 공통 차이, 연동 전략). v3 서버·DB 연결 및 백엔드 수정 없음.
- 검증: `ml/experiments/e2e/verify_hyojasin_elder_safety.py` 신규 — **43/43 통과, JS 오류 0건**(상태 버튼 6개 각각 취소/확인, 긴급 요청 취소·확인·10초 중복, 안부 카드 도움 요청 확인 단계, A/B/C 대상자별 복지사 알림, 낙상 보호자 알림 대상자별 전달, 보호자 C 공유 중단·API 403·복지사 인계·알림). `verify_hyojasin_web.py` 어르신 흐름 선택자 갱신(130개), `pytest tests -q` 142 passed.

## v3 연동 웹 완성 — AI 추천 검토·보호자 신청·실서버 연동 (2026-12-19)
- **보존**: `static/`, `app/`, `data/presentation.db`, 8000 포트 데모는 수정·중지·초기화하지 않음. `pytest tests -q` 142 passed, 8000 포트 200 확인.
- **v3 런타임**: `v3_runtime/pgdata`(PG 17, 55440, `hyojasin_v3`/`care_app`)에 `004_recommendation_workflow.sql` 적용, v3 FastAPI 8101 재기동, `v3_web_server.py` 8100(정적 + `/api/*` 프록시) 기동. `v3_runtime/start_v3_env.sh`·`stop_v3_env.sh` 추가(왕복 검증).
- **실서버 연결**: 로그인·`/me`·`/elders`·`/elders/{id}`·`/map/risk`·`/me/today`·`/me/elders`·`/elders/{id}/live`(9번 시연자 `received_at:null` → 미수신)·위치 동의/전송/철회·관리자 위치 메타·`/welfare/services`(50건 `live`)·원문 상세·`/places/nearby`(51건 `sample`)·`/weather/alerts`(0건 `live`). 추천·신청 API는 라우트 존재하나 시드에 케이스·추천 데이터가 없어 빈 결과 → 예시 모드로 시연하고 상단 고지.
- **프론트**: `web_v3/`에 로그인·어르신·보호자·복지사·관리자 화면. 복지사 `AI 추천 검토`(5종 판단·데이터 품질·보행 근거 그래프·후보별 승인/보류/반려·사유·보호자 안내/내부 메모 분리·확인 모달·저장/알림 실패 분리·재전송·동시성/새 버전 재확인·이력·자동 갱신 중 초안/펼침/초점 유지), 보호자 `관리자가 승인한 추천 서비스`(알림 읽음 구분·상세·이용 조건 확인 필요·승인/자격 구분·온라인/앱/도움 요청 3종·미승인 비노출·상태 변경/조회 실패 시 차단), `예시 시연 도구`(시나리오 A~G·실패 주입·공유 동의·새 버전·실서버 API 확인).
- **검증(Playwright, JS 오류 0)**: 메인 흐름 29/29, 시나리오 26/26, 실패 주입·신청 방법 36/36, 동시성·버전·공유·저장소 오류·초안 유지 28/28, 실서버 7계정·위치·공공데이터 40/40, 반응형(360/390/768/1280/1440) 122/122, API 권한 24/24. 스크린샷 `v3_runtime/screenshots/`.
- **문서**: `V3_WEB_GUIDE.md` 신규, `INTEGRATION_ANALYSIS_TELESCOPEFISH_V3.md` 13절, `README.md`, `PROMPTS.md` 갱신, `AI_RECORDS/` 갱신.

## v3 실서버 전면 연동 — 발표 준비·검증 사본 분리 (2026-12-19)
- **발표용 DB 보존**: `hyojasin_v3`는 승인 전 상태 유지(`recommendation_review_events=0`, `guardian_service_requests=0`, 케이스 6 추천 14개 전부 `pending`, `elder_reports=0`, `cases=1`, `agent_runs=1`, `recommendation_items=14`). 새 추천 실행 없음. 8000·8020 환경 유지.
- **실서버 연결 화면**:
  - 복지사: 우선 확인 대상자 정렬(긴급·미해결 이관 → 자동 안부 확인 → 확정 점수 → 부분 점수 상한 → 기준선 형성·수집 확인), 대상자 상세(돌봄 필요도 확정/가능 범위 50~65점·확인 항목, 일별 활동 그래프, 보행 안정성, 실시간 센서 미수신·압력 미표시·자이로 미제공, AI 추천 연계), 케이스 상세, AI 추천 검토(실서버 `quotes` 원문 항상 표시·AI 설명과 분리, 서비스별 승인/보류/반려, 확인 모달, 최신 상태 재확인, `POST /recommendations/{id}/review`), 신청 도움 요청 확인·`PATCH /service-requests/{id}` 진행 관리, 시연 도구.
  - 보호자: `/me/elders` 현재 상태, `/me/recommendations` 승인된 서비스만 표시(5초 갱신), 앱 안 알림(승인 결과 기준·읽음 로컬), 상세(이용 조건 확인 필요·담당자 안내·공공데이터 원문·공식 신청 링크·신청 도움 요청·진행 상태), 다른 보호자 직접 접근 차단.
  - 어르신: `/me/today` 현재 상태·슬리퍼 연결·오늘 걸음, `POST /me/reports` 오늘의 상태 선택 6종·긴급 도움 요청(확인 모달·SOS 케이스 생성), 위치 동의/전송/철회. 안부 확인 응답은 준비 중.
  - 관리자: 대상자·위치 메타·실시간 수신·케이스 읽기 전용(관리자 403인 `/map/risk`·`/cases/{id}/recommendations` 호출하지 않음), 시연 초기화 안내.
- **검증 환경 분리**: `v3_runtime/start_verify_env.sh`가 발표용 DB를 읽기 전용 덤프해 `hyojasin_v3_verify` 생성 → 8111 백엔드 + 8110 웹. `stop_verify_env.sh`로 검증 환경만 종료. `reset_demo_state.sh`는 케이스 6 검토 이력·요청만 삭제(로컬 트리거 일시 비활성화)하고 추천을 pending으로 되돌림.
- **검증 결과(검증 사본 8110/8111, JS 오류 0)**: `v3_runtime/verify/` — `verify_real_flow.py` 51/51, `verify_responsive.py` 114/114, `verify_other_screens.py` 28/28, 어르신 상태·긴급 보고 9/9 → **202/202 통과, 실패 0**. 발표용 8100 읽기 전용 스모크 통과(승인 전 상태).
- **문서·기록**: `V3_WEB_GUIDE.md` 최종 업데이트, `INTEGRATION_ANALYSIS_TELESCOPEFISH_V3.md` 14절, `README.md`, `PROMPTS.md`, `AI_RECORDS/` 갱신. 스크린샷 `v3_runtime/screenshots/final_*.png`(이전 예시 모드 스크린샷은 `archive_example_mode/`).
