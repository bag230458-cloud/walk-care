# 걸음으로 잇는 돌봄 — 효자신

> **파밍톤 28조 슬리피 팀** · 스마트 슬리퍼로 어르신의 걸음을 살피고, 활동 변화에서 복지서비스 추천·승인·신청까지 잇는 돌봄 서비스

🔗 **배포 링크**: [https://hyojasin.onrender.com](https://hyojasin.onrender.com) (Render 무료 서버라 첫 접속 시 깨어나는 데 1분 정도 걸릴 수 있습니다)

![효자신 복지사 AI 추천 검토 화면](v3_runtime/screenshots/final_04_worker_review_ready.png)

## 1. 프로젝트 소개 및 서비스 개요

**효자신**은 스마트 슬리퍼(ESP32-C3 + MPU-6050 + FSR402)로 수집한 보행·압력 데이터를 분석해 어르신의 활동 변화를 조기에 발견하고, 담당 복지사가 공공데이터 근거를 확인해 복지서비스를 검토·승인하면 보호자가 승인 알림을 받아 공식 신청 페이지로 이동하거나 신청 도움을 요청할 수 있는 돌봄 연계 서비스입니다.

- **어르신**: 오늘 걸음·슬리퍼 연결 상태·현재 상태를 확인하고, 오늘의 상태(괜찮아요/몸이 아파요 등)와 긴급 도움 요청을 전달합니다. 스마트폰 위치 정보 공유 동의·전송·철회를 선택할 수 있습니다.
- **보호자**: 연결된 어르신의 현재 상태와 활동 변화를 확인하고, 담당 복지사가 **승인한** 추천 서비스만 알림·카드·상세로 확인해 공식 신청 페이지로 이동하거나 신청 도움을 요청합니다.
- **담당 복지사**: 우선 확인 대상자, 활동 변화·보행 안정성·실시간 센서·돌봄 필요도·케이스·AI 추천 검토·승인/보류/반려·보호자 신청 도움 요청 진행 상태를 관리합니다.
- **시연 관리자**: 대상자·위치 메타·실시간 수신·케이스 목록을 읽기 전용으로 확인합니다. 추천 검토·승인은 담당 복지사만 할 수 있습니다.

프로젝트에는 두 가지 실행 버전이 있습니다.

| 버전 | 위치 | 포트 | 용도 |
|---|---|---|---|
| **기존 발표용 시연** | `app/` + `static/` + `data/presentation.db`(로컬 생성) | 8000 | Python stdlib + SQLite 기반 시연. 가상 A/B/C, 4모델 비교, 가상 낙상 시연, 상담·복지 연계 |
| **신규 서비스(v3)** | `telescopefish-backend-v3/server` + `web_v3/` + `v3_web_server.py` | 8100(웹) / 8101(API) | FastAPI + PostgreSQL 17 + RAG + 추천 검토·승인·보호자 신청·위치·실시간 수신 |
| 실험용 웹(레거시) | `web/` | — | 독립 실험 웹. **배포하지 않음** |
| v3 패키지 내 시험용 웹(레거시) | `telescopefish-backend-v3/web/` | — | 과거 React 시험판. **배포하지 않음** |

## 2. 해결하고자 하는 사회 문제

- 혼자 사는 어르신은 외출·식사·걸음의 변화가 있어도 누군가 먼저 알아차리기 어렵습니다.
- 경로식당 명단에 있어도 걷기가 힘들어지면 식사를 거르게 되고, 복지서비스는 여러 기관에 흩어져 있어 보호자와 현장 담당자가 적절한 지원을 찾기 어렵습니다.
- 활동량 감소는 질병·낙상의 확정 신호가 아니므로, **단정하지 않고** 데이터 품질과 한계를 함께 보여주며 복지사가 근거를 확인해 판단할 수 있어야 합니다.

## 3. 프로젝트 개발 배경과 목표

- **목표**: “걸음 변화 → 기준선 이탈 탐지 → AI 추천(공공데이터 원문 근거) → 복지사 승인 → 보호자 알림·신청”의 흐름을 실제 서비스 수준의 웹·백엔드·DB로 구현합니다.
- **원칙**: 공개 데이터 성능과 자체 실측 성능을 구분하고, 가상 시연과 실제 서버 연동 결과를 구분합니다. 구현되지 않은 기능은 “준비 중”으로 표시하며 가짜 데이터로 채우지 않습니다.
- **보존**: 기존 8000/8020/8014/8100/8101 로컬 시연 환경은 발표용 백업으로 유지합니다.

## 4. 팀원 및 역할 분담

**28조 슬리피 팀** — 개인 이름·연락처 등 팀원 개인정보는 저장소에 포함하지 않았습니다. 역할별 담당 범위는 다음과 같습니다.

| 역할 | 담당 범위 |
|---|---|
| 기획·PM·발표 | 문제 정의, 4분 시연 시나리오, 요구사항·문서 정리, 최종 검증 |
| 백엔드·DB | FastAPI 인증·권한, PostgreSQL 스키마·마이그레이션(001~005), 시드, 케이스·분석·추천·신청·위치 API |
| AI·ML | SIMUL/PMData EDA·전처리, LR/XGBoost/1D-CNN/CNN-LSTM 학습·평가, 과적합·누수 검증, 오른발 모델, MAD/CUSUM, 보행 균형 분석 |
| RAG·공공데이터 | 공공데이터 API 수집, 원문 저장·BM25 검색, 에이전트 추천, 인용 검증, 복지사 승인·보호자 신청 |
| 프론트엔드 | 최종 디자인(`static/`), v3 연동 웹(`web_v3/`), 역할별 화면·접근성·반응형 |
| 하드웨어·펌웨어 | ESP32-C3 Super Mini, MPU-6050·FSR402, 좌우 슬리퍼, 50Hz 측정·1초 전송·재연결, 배선도 |
| GPS·분석 | 스마트폰 위치 동의·전송, 8014 독립 시험 환경, 보행 균형·품질 게이트 분석 |

## 5. 전체 시스템 아키텍처 및 데이터 흐름도

```mermaid
flowchart LR
  subgraph Device["스마트 슬리퍼 (좌/우)"]
    ESP["ESP32-C3 Super Mini<br/>MPU-6050 + FSR402 ×2"]
  end
  subgraph Phone["스마트폰"]
    GPS["위치 동의·전송"]
  end
  subgraph Web["웹 (web_v3 / static)"]
    E["어르신 화면"]
    G["보호자 화면"]
    W["담당 복지사 화면"]
    A["시연 관리자 화면"]
  end
  subgraph V3["telescopefish-backend-v3 (FastAPI)"]
    AUTH["인증·권한"]
    ING["/ingest/batch 수신·품질"]
    ANA["일별 지표·기준선·MAD/CUSUM·돌봄 필요도"]
    RAG["공공데이터 캐시·BM25 RAG·에이전트"]
    REC["추천 항목·검토 이력·보호자 신청"]
    LOC["위치 동의·스냅샷"]
  end
  PG[("PostgreSQL 17 / Supabase<br/>care_app 스키마")]
  PUB["공공데이터포털 API"]
  LLM["LLM (선택, 없으면 규칙 기반)"]

  ESP -->|"POST /api/v1/ingest/batch<br/>X-Device-Key, 50Hz 1초 묶음"| ING
  GPS -->|"PUT/POST /elders/{id}/location*"| LOC
  E --> AUTH
  G --> AUTH
  W --> AUTH
  A --> AUTH
  ING --> PG
  ANA --> PG
  LOC --> PG
  PUB -->|"DATA_GO_KR_KEY (선택)"| RAG
  RAG --> LLM
  RAG --> REC
  REC --> PG
  W -->|"추천 검토·승인/보류/반려"| REC
  G -->|"승인된 서비스 조회·신청 도움 요청"| REC
  ANA -->|"활동 변화·점수·케이스"| REC
  AUTH --> PG
```

- **센서 → 수신**: 50Hz 9열 `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]`을 1초 묶음(1~60행)으로 `POST /api/v1/ingest/batch`에 전송합니다. 서버는 `X-Device-Key`를 SHA-256 해시로 검증하고 중복·순서·재부팅·시계 이상을 기록합니다.
- **분석**: 일별 지표 → 개인별 기준선(중앙값/MAD) → MAD 급락·CUSUM 점진 하락 → 돌봄 필요도(활동 40 + 안정성 20 + 복지 공백 30 + 환경 10) → 케이스 생성.
- **추천**: 공공데이터 원문을 BM25로 검색해 후보·근거를 만들고, LLM 키가 있으면 설명을 보강합니다. 키가 없어도 규칙 기반 후보·인용으로 동작합니다.
- **승인·신청**: 복지사가 서비스별로 승인/보류/반려하면 승인된 항목만 보호자 `/me/recommendations`에 노출됩니다. 보호자는 공식 신청 링크로 이동하거나 신청 도움을 요청하고, 복지사가 진행 상태를 갱신합니다.
- **낙상 의심 감지**: 양발 최근 원시 데이터에서 급격한 자이로 변화, 양발 압력 하락, 이후 저활동 순서를 규칙으로 확인해 `fall_events`를 만들고 본인→보호자→복지사 확인 상태 전이와 인앱 알림을 기록합니다. 낙상 확정·의료 진단이 아니며 실제 슬리퍼·사람 데이터 검증 전까지 합성 신호 검증 결과만 사용합니다. GPS는 유효 동의 위치만 연결하고 RAG 후보 요청 실패는 알림·상태를 되돌리지 않습니다.

## 6. 사용 기술 스택

| 영역 | 기술 |
|---|---|
| 프론트엔드 | Vanilla HTML/CSS/JavaScript (외부 CDN·빌드 도구 없음), SVG 차트·발 압력 도식, 해시 라우팅 |
| 신규 백엔드 | Python 3.11+ (로컬 3.14 검증), FastAPI 0.168.3, Uvicorn 0.35.0, psycopg 3.2.12, Pydantic |
| 기존 시연 백엔드 | Python stdlib `http.server`, SQLite, NumPy/ONNX Runtime/XGBoost(선택) |
| DB | PostgreSQL 17 (로컬), Supabase PostgreSQL(배포 설계), 스키마 `care_app`, 마이그레이션 001~006 |
| AI/ML | scikit-learn, XGBoost, LightGBM, PyTorch, ONNX, ONNX Runtime(CPU), NumPy, pandas, SciPy |
| RAG | 공공데이터 원문 청크, BM25 검색, 규칙 기반 후보 + 선택적 LLM(OpenRouter) |
| 하드웨어 | ESP32-C3 Super Mini, MPU-6050, FSR402 ×2, Arduino C++ |
| 검증 | pytest, Playwright(Chromium/WebKit), GitHub Actions 없음(로컬 검증) |
| 배포 | Render Web Service(Blueprint `render.yaml`), Supabase PostgreSQL, `deploy/start_render.sh` |

## 7. 스마트 슬리퍼 하드웨어 구성

![스마트 슬리퍼 배선도](docs/hardware/slipper-wiring.svg)

- **ESP32-C3 Super Mini** 2대(왼발 `SL01-L`, 오른발 `SL01-R`)에 각각 **MPU-6050**(6축 IMU)과 **FSR402** 2개(뒤꿈치·발볼)를 연결합니다.
- 50Hz(20ms)로 IMU 6축 + FSR 2채널을 측정하고 1초마다 1묶음(최대 60행)을 JSON으로 전송합니다.
- FSR 원값은 0~4095를 그대로 보존하며 4095 포화도 원값 그대로 기록합니다. IMU 실패 행은 6값 `null`로 보냅니다.
- 펌웨어: `telescopefish-backend-v3/firmware/slipper/` (`slipper.ino`, `config.h`, `sensors.h`, `gait.h`, `batch.h`, `uplink.h`), 설정 예시 `secrets.example.h`.
- 실제 비밀 설정 `secrets.h`, `secrets.left.h`, `secrets.right.h`는 저장소에 포함하지 않았습니다.

## 8. 센서 데이터 수집 및 통신 과정

1. 펌웨어가 Wi-Fi(2.4GHz 핫스팟)에 연결하고 `SERVER_URL`의 `/api/v1/ingest/batch`로 전송합니다.
2. 헤더 `X-Device-Key`의 키 해시가 `devices` 테이블의 `SL01-L`/`SL01-R` 해시와 일치해야 저장됩니다(불일치 401, 발 불일치 400). 웹 프록시(`v3_web_server.py`)는 `POST /api/v1/ingest/batch` 경로에만 `X-Device-Key`를 전달하며 다른 API 경로에는 전달하지 않고 로그에도 남기지 않습니다.
3. 서버는 `(device_id, boot, seq)` 중복을 `duplicate:true`로 응답하고 통계를 늘리지 않습니다. 재부팅(`boot` 변경) 시 stride를 초기화하고, 10초 초과 지연·미래 시각은 저장하되 동작 신호를 만들지 않습니다.
4. `GET /api/v1/elders/{id}/live`는 최근 10초를 25Hz(최대 250점)로 보여줍니다. 250점은 정상 표시이며 수신 누락이 아닙니다. 한쪽만 수신하면 반대쪽은 `null`, 3초 이상 수신이 없으면 양쪽 `null`, `received_at`은 마지막 수신 시각을 유지합니다.
5. **수신이 없으면 0걸음·활동 감소로 해석하지 않습니다.** `received_at === null`이면 화면은 “미수신”으로 표시하고 압력 값을 만들지 않습니다.
6. `deviation:null`은 “평소 걸음을 아직 학습하지 않았습니다(판정 보류)”이며, 실측 검증 전 좌우 비교·추천 근거로 사용하지 않습니다.

## 9. AI 학습 데이터 및 전처리

- **SIMUL**: 75개 파일·32명, 80Hz IMU, 보행/서기 2클래스(계단·엘리베이터 제외). 50Hz로 리샘플링해 2초 100샘플·1초 이동 윈도우로 분할하고 참여자 단위 22/5/5로 나눴습니다(Train 19,934 / Validation 3,697 / Test 4,725). 라이선스 CC-BY-SA-4.0.
- **PMData**: 16명의 Fitbit `steps.json`만 사용(약 75MB). 하루 360분 이상 관측·중복 충돌 없음 조건으로 유효일을 정하고, 미래 데이터를 참조하지 않는 시간순 기준선·MAD Z·CUSUM을 적용했습니다. 라이선스 CC BY 4.0.
- **전처리·특징**: IMU 단위 변환(MPU-6050 LSB → m/s², rad/s), 36개 특징 선택, 정규화 정보 `ml/models/preprocessor.json`, 특징 이름 `feature_names.json`.
- **누수·과적합 검증**: 참여자 단위 분할, Group 5-Fold/LOSO, leakage audit, calibration·overfitting 분석 결과를 `ml/experiments/generalization/`에 포함했습니다.
- 원본·전처리 대용량 데이터(`ml/data/raw`, `ml/data/processed`, `right_foot/data` 등)는 저장소에 포함하지 않았습니다. 다운로드·재현 방법은 [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md)를 참고하세요.

## 10. 머신러닝·딥러닝 모델 선정 과정

- **Logistic Regression**: 36개 선택 특징으로 해석 가능한 기준선 모델.
- **XGBoost / LightGBM**: 특징 중요도·비선형 패턴 비교.
- **1D-CNN**: 12채널 IMU 시계열의 지역 패턴 학습.
- **CNN-LSTM**: 12채널(양발 6+6) 시계열의 시간 의존성 학습. ONNX로 변환해 CPU 추론.
- **오른발 전용 모델**: 6채널 CNN-LSTM·1D-CNN·LR을 별도 실험했고, 한쪽 발만 수신할 때 사용할 수 있는 경로를 마련했습니다(왼발 단독 모델은 없어 `unavailable`).
- **v3 참고 추론**: `app/analysis/reference.py`가 CNN-LSTM ONNX를 참고용으로 호출합니다. 결과는 항상 `reference_only=true`, `validated_for_recommendation=false`, `rag_eligible=false`이며 점수·RAG·보호자 알림 근거로 사용하지 않습니다. 모델 로딩/추론 실패 시 `unavailable`로 표시하고 서비스는 계속 동작합니다.

## 11. 모델 성능 비교 및 검증 결과

| 모델 | Accuracy | Macro F1 | 비고 |
|---|---:|---:|---|
| 12채널 CNN-LSTM | 0.999788 | 0.999694 | 공개 SIMUL Test, 참여자 분리 |
| 12채널 1D-CNN | 0.999788 | 0.999694 | 공개 SIMUL Test |
| Logistic Regression (36특징) | — | 0.998467 | 공개 SIMUL Test |
| 오른발 6채널 CNN-LSTM | 0.999153 | 0.998774 | 공개 SIMUL Test |

![모델 비교](ml/figures/06_model_comparison.png)
![DL 학습 곡선](ml/figures/11_dl_training_curves.png)

- **해석 한계**: SIMUL은 실제 스마트 슬리퍼·어르신 데이터가 아니며, 과제 용이성·전환 구간 성능 하락·계단/엘리베이터 오분류·Group 5-Fold 미실시 등의 한계가 있습니다. **실측 슬리퍼 정답 라벨이 없어 실측 정확도·F1은 산출하지 않았습니다.**
- **PMData**: 인위적으로 주입한 활동 감소에 대한 통계적 탐지 성능이며 실제 위기 예측·임상 성능이 아닙니다. 60% 급감 결합/CUSUM 15/16(93.8%), 80% 16/16(100%), 40% 10/16(62.5%), 점진 60% 9/16(56.3%) — 상세 `ml/reports/pmdata_report.md`.
- **보행 균형·안정성**: 실제 오른발 처리 데이터 1개(3,450샘플)로 탐색적 분석, 품질 게이트·결측 인접 이벤트 제외, 실제 데이터는 모든 지표 `limited/unavailable/blocked`, RAG 허용 그룹 0개. 상세 `ml/experiments/balance_stability/BALANCE_ANALYSIS_REPORT.md`.

![PMData 탐지율 비교](ml/experiments/pmdata/figures/07_algorithm_detection_rate_comparison.png)
![보행 압력 접촉 분석](ml/experiments/balance_stability/outputs/figures_balance/01_pressure_contacts.png)

## 12. 개인별 보행 기준선 및 이상 탐지

- **기준선**: 개인별 유효일의 걸음 수 중앙값·MAD(최대 28일, 최소 5일). 결측·무효일은 판정에서 제외하고 0으로 채우지 않습니다.
- **급락 탐지**: Modified Z 기반 2일 연속 급락(첫날 75% 조건) + 회복 조건.
- **점진 하락**: 최근 14일 vs 앞 기준선의 CUSUM(드리프트 0.5, 한계 4.0, 최소 5일 연속, 최근 중앙값 80% 이하).
- **실시간 편차**: 저장된 10초/30초 보행 프로필과 최근 10초 창을 비교합니다. 프로필이 없으면 `deviation:null`(판정 보류)입니다.
- **현재 데모 데이터**: 어르신 B는 가상 일별 28일 기준선(평소 4,000걸음) + 최근 2일 1,900/1,850걸음으로 `sudden_drop`, 변화 시작일 2026-12-18로 계산됩니다. 이는 **수동 예시 입력(자동 탐지 아님)**으로 케이스 사유에 표시됩니다.

## 13. 돌봄 필요도 점수 산출 방식

- **구성**: 활동 변화 40점 + 보행 안정성 20점 + 복지 공백 30점 + 환경 위험 10점 (가중치 버전 `demo-1`, 임상·현장 검증 전).
- **확정 점수**: 모든 구성 항목이 확인되어 최소=최대이면 확정 점수와 등급(`low`/`watch`/`high`)을 표시합니다.
- **가능 범위**: 일부 항목이 미확인이면 `score_range`(예: 50~65점)와 `missing`(확인 필요 항목)을 함께 표시합니다.
- **현재 데모 결과**: 어르신 B는 활동 35점, 안정성 0점, 복지 공백 15~30점, 환경 0점으로 **50~65점 가능 범위**, 확인 필요 항목 `welfare_gap`, `stride_length`입니다. (요구 시나리오의 46~76점과 차이가 있어 `docs/FINAL_VERIFICATION_HANDOFF.md`에 원인과 DB 전달 사항을 기록했습니다. 점수 규칙을 임의로 고정하지 않았습니다.)
- **정렬**: 복지사 오늘 화면은 ① 긴급 도움·미해결 이관 → ② 자동 안부 확인 필요 → ③ 확정 점수 높은 순 → ④ 부분 점수 상한 높은 순 → ⑤ 기준선 형성 중·수집 확인 필요 순으로 정렬합니다.

## 14. 공공데이터 및 RAG 기반 복지서비스 추천

- **수집**: 중앙부처·지자체 복지서비스, 사회복지시설, 무료급식소, 기상특보를 공공데이터포털 API로 수집합니다(`DATA_GO_KR_KEY` 필요). 키가 없으면 `telescopefish-backend-v3/data/samples/`의 공개 샘플로 동작합니다.
- **저장·검색**: `welfare_services`, `places`, `weather_alerts`, `rag_documents`, `rag_chunks`에 저장하고 BM25 기반 검색으로 후보를 찾습니다.
- **추천**: 규칙 기반 후보(활동 변화 유형·복지 공백·안전) + RAG 검색 + 선택적 LLM 설명 보강. LLM 키가 없거나 실패하면 규칙 기반 후보와 원문 인용으로 계속 동작합니다.
- **근거 표시**: 추천 서비스 카드에서 **AI 작성 설명**(추천 이유·지원 방향)과 **공공데이터 원문 인용**(섹션·출처·조회 시각)을 분리해 접지 않고 표시합니다. 원문 인용이 없는 서비스는 승인할 수 없습니다.
- **검증**: 다른 서비스의 청크를 인용하면 결과를 폐기하고, 검색 근거가 0개면 LLM을 호출하지 않고 규칙 후보를 반환합니다.

## 15. 복지사 승인 및 보호자 신청 과정

1. 복지사가 케이스의 최신 추천을 조회합니다(`GET /cases/{id}/recommendations`). 서비스별로 승인/보류/반려와 판단 사유, 승인 시 보호자 안내를 입력합니다.
2. `POST /recommendations/{item_id}/review`가 검토 이력을 추가하고 상태를 갱신합니다. **추천 제외(`excluded`), 데이터 신뢰도 `high` 아님, 서비스 원문 인용 없음**은 서버가 409로 승인을 차단합니다.
3. 승인된 항목만 보호자 `GET /me/recommendations`에 나타납니다. 보류·반려 항목은 목록·알림·상세·신청 어디에도 노출되지 않습니다.
4. 보호자는 상세에서 이용 조건 확인 필요·담당자 안내·공공데이터 원문을 확인하고, 공식 신청 링크가 있으면 `서비스 신청하기`로 새 창을 엽니다(열림까지만 안내). 또는 `신청 도움 요청`(`POST /me/recommendations/{id}/request`)을 보냅니다.
5. 복지사는 `GET /service-requests/{id}`와 `PATCH /service-requests/{id}`로 `도움 요청 접수 → 신청 진행 중 → 기관 접수 확인 → 이용 시작` 단계와 처리 메모를 관리합니다.

| 복지사 검토 | 보호자 알림 | 보호자 상세·신청 |
|---|---|---|
| ![복지사 검토](v3_runtime/screenshots/final_06_worker_review_after.png) | ![보호자 알림](v3_runtime/screenshots/final_07_guardian_before_read.png) | ![보호자 상세](v3_runtime/screenshots/final_08_guardian_detail_before_request.png) |

## 16. 데이터베이스 구조

- **DB**: PostgreSQL 17, 스키마 `care_app` (Supabase 배포 시 동일 스키마 사용).
- **마이그레이션**: `telescopefish-backend-v3/server/migrations/001_init.sql` ~ `005_recommendation_guards.sql`
  - `001_init.sql`: 계정·대상자·보호자·동의·기기·케이스·일별 지표·기준선·점수·상담·서비스 연계·알림 등 기본 업무 테이블
  - `002_workflow.sql`: 케이스·안부·상태 보고 등 워크플로
  - `003_rag.sql`: 공공데이터 캐시·RAG 문서/청크/검색
  - `004_recommendation_workflow.sql`: 추천 항목·검토 이력·보호자 신청·요청 이력·위치 스냅샷
  - `005_recommendation_guards.sql`: 제외/저신뢰 승인 차단, 현재 revision·동의·연결 재검증, 상담 연계 중복 차단
- **주요 관계**: `users` 1—N `elders`(담당 복지사), `users` N—M `elders`(`guardians`), `elders` 1—N `consents`/`daily_metrics`/`baselines`/`care_scores`/`cases`, `cases` 1—N `agent_runs` 1—N `recommendation_items` 1—N `recommendation_review_events`, `recommendation_items` 1—0..1 `guardian_service_requests` 1—N `guardian_service_request_events`, `elders` 1—N `elder_locations`.
- **초기 데이터**: `python -m app.seed`(계정 7·대상자 9·보호자 7·동의 18·기기 2) + `tools/seed_virtual_demo.py`(어르신 B 가상 30일·케이스·추천 14개) + `welfare.service.load_samples`(공공데이터 샘플 134건·RAG).
- 상세 스키마·API 계약: `telescopefish-backend-v3/docs/api-db-spec.md`, `telescopefish-backend-v3/server/migrations/`.

## 17. 역할별 주요 웹 화면

### 담당 복지사
- **오늘**: 우선 확인 대상자 정렬, 지역별 위험도, 진행 중 케이스.
- **대상자 상세**: 돌봄 필요도(확정/가능 범위), 활동 변화 그래프, 보행 안정성, 실시간 센서(미수신 시 압력 미생성), AI 추천 연계.
- **AI 추천 검토**: AI 작성 설명과 공공데이터 원문 인용 분리, 서비스별 승인/보류/반려, 신청 도움 요청 확인·진행 상태 변경.

![복지사 오늘](v3_runtime/screenshots/final_01_worker_today.png)
![복지사 대상자 상세](v3_runtime/screenshots/final_02_worker_elder_B.png)
![복지사 AI 추천 검토](v3_runtime/screenshots/final_04_worker_review_ready.png)

### 보호자
- 연결된 어르신 현재 상태, 승인된 추천 서비스 알림·카드·상세, 이용 조건 확인 필요, 공공데이터 원문, 공식 신청 링크, 신청 도움 요청·진행 상태.

![보호자 상세](v3_runtime/screenshots/final_08_guardian_detail_before_request.png)
![보호자 신청 도움 요청](v3_runtime/screenshots/final_09_guardian_requested.png)

### 어르신
- 오늘 걸음·현재 상태·슬리퍼 연결, 오늘의 상태 선택(괜찮아요/몸이 아파요 등)·긴급 도움 요청, 위치 정보 공유 동의·전송·철회.

![어르신 화면](v3_runtime/screenshots/final_15_elder2_real.png)

### 시연 관리자
- 대상자·위치 메타·실시간 수신·케이스 읽기 전용, 시연 초기화 안내.

![관리자 화면](v3_runtime/screenshots/final_17_admin_elder_B.png)

### 센서 수신 중단(추가 시나리오)
- 시연자 9번 `/live.received_at:null` → 미수신, 압력 4곳 모두 미수신, 자이로 시계열 미제공 안내.

![센서 미수신](v3_runtime/screenshots/final_13_worker_elder_9_sensor_down.png)

## 18. 프로젝트 디렉터리 구조

```text
.
├── README.md
├── render.yaml                  # Render Blueprint
├── deploy/                      # Render 시작·시드·환경변수 예시·배포 가이드
├── app/                         # 기존 시연 백엔드 (Python stdlib + SQLite, 8000)
├── static/                      # 최종 효자신 웹 디자인 (기존 시연용)
├── web_v3/                      # 신규 v3 연동 웹 (어르신·보호자·복지사·관리자)
├── v3_web_server.py             # web_v3 정적 서빙 + /api/* 프록시 (로컬 전용 통합 로그인 포함)
├── telescopefish-backend-v3/    # FastAPI v3 서버·마이그레이션·펌웨어·GPS·문서·샘플
│   ├── server/app/              # auth, elders, cases, analysis, ingest, welfare, rag, agent, recommendations, locations, reports
│   ├── server/migrations/       # 001~005 SQL
│   ├── firmware/                # ESP32-C3 펌웨어, 테스트, mock 서버
│   ├── gps/                     # 8014 독립 GPS·슬리퍼 수신 시험 환경
│   ├── data/                    # 공공데이터 샘플
│   └── docs/                    # 설계·API·기능 명세
├── ml/                          # AI/ML 학습·평가·실험·모델·그래프·보고서
│   ├── models/                  # ONNX·joblib·메타데이터
│   ├── training/ evaluation/    # 학습·평가 코드·결과
│   ├── experiments/             # generalization, loso, pmdata, balance_stability, right_foot 등
│   ├── figures/ reports/        # 그래프·보고서
│   └── data/download_simul.sh   # 원본 데이터 다운로드 스크립트(원본은 미포함)
├── tests/                       # 기존 시연 백엔드 회귀 테스트
├── web/                         # 실험용 웹(레거시, 배포 안 함)
├── v3_runtime/                  # 로컬 실행 스크립트·검증 스크립트·최종 스크린샷
├── docs/                        # 상세 문서·배포·데이터 출처·AI 요약·배선도
├── data/cache/ data/samples/    # 기존 팀원 수집 공공데이터 샘플
└── scripts/build_cache.py       # 공공데이터 캐시 빌드 스크립트
```

## 19. 설치 및 실행 방법

### 19-1. 기존 발표용 시연 (8000)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r ml/requirements.txt   # ML 기능 사용 시 (기본 stdlib 시연은 불필요)
WALKCARE_DEVICE_TOKEN=change-me .venv/bin/python -m app.server --host 0.0.0.0 --port 8000 --db data/presentation.db
# 접속: http://127.0.0.1:8000/  (시연 계정 선택, 비밀번호 없음)
```

### 19-2. 신규 v3 서비스 (로컬, 8100/8101)

```bash
# 1) PostgreSQL 17 준비 (예: Homebrew) 후 v3_runtime/env.sh 작성
cp v3_runtime/env.example.sh v3_runtime/env.sh
# env.sh에서 SECRET_KEY, DEMO_PASSWORD, DEVICE_KEYS를 새 값으로 설정

# 2) v3 서버 가상환경
cd telescopefish-backend-v3/server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd ../..

# 3) 실행 (PG 55440 + FastAPI 8101 + 웹 8100)
./v3_runtime/start_v3_env.sh

# 4) 최초 1회 초기 데이터 (계정·대상자·공공데이터 샘플·어르신 B 가상 활동·케이스·추천)
source v3_runtime/env.sh
telescopefish-backend-v3/server/.venv/bin/python deploy/seed_render.py
# 접속: http://127.0.0.1:8100/
```

- **시연 통합 로그인**: 역할(어르신/보호자/담당 복지사/시연 관리자)을 선택하고 아이디 `admin` + 시연 비밀번호를 입력하면 선택한 역할의 대표 시연 계정으로 로그인됩니다(어르신→`elder2`, 보호자→`guardian1`, 담당 복지사→`worker1`, 시연 관리자→`admin1`). 로컬에서는 `LOCAL_UNIFIED_LOGIN=1` + localhost 요청일 때 비밀번호 `admin`을 사용하고, 공개 Render에서는 `UNIFIED_DEMO_LOGIN=1` + `UNIFIED_DEMO_PASSWORD`(미설정 시 `DEMO_PASSWORD`)로 동작합니다. 공개 환경에서 `admin`/`admin`은 거부됩니다. 기존 빠른 로그인 버튼은 로컬에서만 동작합니다.
- **검증용 사본 환경**: `./v3_runtime/start_verify_env.sh` → `http://127.0.0.1:8110/` (발표용 DB는 읽기만 하고 `hyojasin_v3_verify` 사본에서 승인·신청 검증). 종료 `./v3_runtime/stop_verify_env.sh`.
- **발표 전 초기화**: `./v3_runtime/reset_demo_state.sh` (케이스 6의 검토 이력·요청만 삭제, 추천 pending).

### 19-3. Render + Supabase 배포

- `render.yaml` + `deploy/start_render.sh` + `deploy/seed_render.py` + `deploy/requirements-render.txt`가 준비되어 있습니다.
- 절차·환경변수·아두이노 수신 주소·주의사항은 [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)를 참고하세요.
- **현재 상태**: Render 서비스 `https://hyojasin.onrender.com`이 배포되어 `/api/v1/health`가 정상 응답합니다. 시연 통합 로그인은 Render 환경변수 `UNIFIED_DEMO_LOGIN=1`과 강한 공통 비밀번호(`UNIFIED_DEMO_PASSWORD`, 미설정 시 `DEMO_PASSWORD`)로 동작하며, 공개 환경에서 `admin`/`admin`은 거부됩니다. 실제 환경변수 값은 저장소·문서에 기록하지 않습니다.

## 20. 실제 시연 시나리오

### 핵심 — 활동량 급감에 따른 복지서비스 추천·승인·신청

1. 로컬 `http://127.0.0.1:8100/`에서 역할을 선택하고 `admin`/`admin`으로 로그인(또는 빠른 로그인 버튼).
2. **담당 복지사**: `오늘`에서 어르신 B가 1순위(미해결 이관)이고 돌봄 필요도 50~65점(일부 정보 부족)임을 확인 → `AI 추천 검토` → 케이스 #6.
3. 추천 서비스 4개 중 승인할 1개를 선택하고 보호자 안내를 입력, 나머지는 보류/반려 사유를 선택 → `선택한 서비스 1개 승인·전달` → 확인 모달 → `승인·전달`.
4. **보호자(`guardian1`)**: “신청할 수 있는 추천 서비스가 도착했어요” 알림 → 상세에서 이용 조건 확인 필요·담당자 안내·공공데이터 원문 확인 → `서비스 신청하기`(공식 복지로 페이지) 또는 `신청 도움 요청`.
5. **담당 복지사**: `신청 도움 요청` 1건 확인 → `신청 진행 중으로 변경` → 보호자 화면에서 상태·시각 확인.

### 추가 — 센서 수신 중단

- 담당 복지사 `오늘` → `시연자` 상세(또는 `시연 도구`)에서 `/elders/9/live`의 `received_at:null` → **미수신** 표시. 좌우 뒤꿈치·발볼 압력 모두 “미수신”으로 표시되고 임의 수치가 생성되지 않습니다.

## 21. 테스트 및 검증 결과

| 구분 | 결과 | 비고 |
|---|---|---|
| 기존 시연 백엔드 회귀 테스트 | **142 passed** | `pytest tests -q` (개발 중 검증) |
| v3 서버 테스트 | **120 passed** | 격리 PostgreSQL, 낙상·알림 API 및 006 마이그레이션 포함(2026-12-19 재검증), `docs/FINAL_VERIFICATION_HANDOFF.md` 참고 |
| 배포 스크립트·시연 로그인 회귀 | **31 passed** | 가짜 값·모의 업스트림, `deploy/test_unified_login.py`·`deploy/test_db_env_safety.py` |
| v3 웹 검증(검증 사본 8110/8111) | **202/202 통과, 실패 0** | 실서버 흐름 51, 반응형 114, 추가 화면 28, 어르신 상태·SOS 9. JS 오류 0(예상 403 제외) |
| 제출용 깨끗한 DB 검증 | 통과 | `hyojasin_render_test`에서 `migrate` → `deploy/seed_render.py` → `deploy/start_render.sh` → API·브라우저 확인 |
| 모델 CPU 추론 | 통과 | `cnn_lstm.onnx`, `right_cnn_lstm.onnx` 합성 0 입력으로 ONNX Runtime 추론 |
| 로컬 통합 로그인 | 통과 | `admin`/`admin` + 4역할, 빠른 로그인 4계정, 비로컬 Host 401 차단 |
| 실제 Render 배포·Supabase·실기기 | **미검증** | Render 계정/API 키·Supabase 연결 문자열·실제 ESP32/스마트폰 없음 |

- 검증 결과 원문: `v3_runtime/verify/last_results.txt`
- 상세: [`docs/V3_WEB_GUIDE.md`](docs/V3_WEB_GUIDE.md), [`docs/FINAL_VERIFICATION_HANDOFF.md`](docs/FINAL_VERIFICATION_HANDOFF.md)

## 22. 구현 한계와 향후 개선 방향

- **미제공 API**: 안부 확인 응답(`/checkins`), 상담 저장·조회, 외부 Push 발송, 기기 관리·시연 초기화 API는 아직 없어 화면에 “준비 중”으로 표시합니다. 인앱 알림 조회·읽음(`/notifications`, `/notifications/read`)과 낙상 의심 API는 구현되어 있습니다.
- **`/me/recommendations`**: 응답에 `elder_id`/`elder_alias`가 없어 다수 어르신과 연결된 보호자의 서비스 카드에서 대상자 구분 표시가 제한됩니다.
- **`/live`**: 자이로 시계열이 포함되지 않아 자이로 변화 그래프는 “미제공”으로 표시합니다.
- **추천 검토**: 서버 일괄 승인·낙관적 잠금(`version`/`If-Match`)·전체 검토 이력 조회 API가 없어 프론트가 서비스별 순차 호출·최신 상태 재확인으로 보완합니다.
- **점수**: 현재 데모 데이터의 돌봄 필요도는 50~65점이며 요구 시나리오 46~76점과 차이가 있습니다(`docs/FINAL_VERIFICATION_HANDOFF.md` 2절).
- **실측 검증**: 실제 보드·FSR 현장 보정·50Hz 실기기 수신·실제 사람 보행 라벨·실제 스마트폰 GPS는 아직 미검증입니다. CNN-LSTM은 공개 SIMUL 기반 참고 추론입니다.
- **배포**: Render/Supabase 실제 배포는 계정·연결 문자열 준비 후 `docs/DEPLOYMENT.md` 절차로 진행해야 합니다.

## 23. 활용 데이터와 외부 라이브러리 출처

- **SIMUL** — Synchronized IMU Dataset of Walking People at Six Body Locations, https://github.com/simpleLoc/SIMUL-dataset, CC-BY-SA-4.0.
- **PMData** — Physical Activity Monitoring Data, https://datasets.simula.no/pmdata/, https://osf.io/vx4bk/, CC BY 4.0 (DOI 10.1145/3339825.3394926).
- **공공데이터포털(data.go.kr)** — 중앙부처·지자체 복지서비스, 사회복지시설, 무료급식소, 기상특보. 각 API 이용 조건에 따릅니다.
- **오픈소스**: FastAPI, Uvicorn, psycopg, Pydantic, NumPy, pandas, SciPy, scikit-learn, XGBoost, LightGBM, PyTorch, ONNX, ONNX Runtime, joblib, pytest, Playwright, httpx, pywebpush.
- 상세 출처·라이선스·재현 방법: [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md).

## 24. AI 활용 내역

- OpenCode 기반 개발 세션에서 `openrouter/deepseek/deepseek-v4.1-flash-1214`를 주 모델로, 일부 1턴은 `openrouter/openai/gpt-6.2-sol`을 사용했습니다(로컬 세션 기록 기준).
- 기획·백엔드·DB·프론트엔드·ML/DL·RAG·펌웨어·GPS·검증·문서 전 영역에 AI를 활용했고, 실제 프롬프트·결과·판단 사유는 [`docs/AI_USAGE_SUMMARY.md`](docs/AI_USAGE_SUMMARY.md)에 요약했습니다.
- 전체 대화 원본과 인증정보가 포함될 수 있는 로컬 기록(`AI_RECORDS/`)은 저장소에 포함하지 않았습니다.

## 문서 안내

- [`docs/V3_WEB_GUIDE.md`](docs/V3_WEB_GUIDE.md) — v3 웹 실행·계정·화면·시연·검증·백엔드 요청 사항
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — Render + Supabase 배포 절차·환경변수·아두이노 수신 주소
- [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md) — 학습 데이터·모델·공공데이터 출처와 재현 방법
- [`docs/AI_USAGE_SUMMARY.md`](docs/AI_USAGE_SUMMARY.md) — AI 활용 내역 제출용 요약
- [`docs/FINAL_VERIFICATION_HANDOFF.md`](docs/FINAL_VERIFICATION_HANDOFF.md) — 최종 검증·점수·모델 추론·한계
- [`docs/WEB_GUIDE.md`](docs/WEB_GUIDE.md) — 기존 발표용 시연 웹 가이드
- [`docs/API_SPEC.md`](docs/API_SPEC.md), [`docs/CONTRACT.md`](docs/CONTRACT.md), [`docs/ARDUINO_INTEGRATION.md`](docs/ARDUINO_INTEGRATION.md), [`docs/INTEGRATION_ANALYSIS_TELESCOPEFISH_V3.md`](docs/INTEGRATION_ANALYSIS_TELESCOPEFISH_V3.md), [`docs/PROGRESS.md`](docs/PROGRESS.md), [`docs/PROMPTS.md`](docs/PROMPTS.md)
