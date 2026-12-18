# 배포 가이드 — Render + Supabase

이 문서는 효자신 v3(신규 FastAPI + PostgreSQL + `web_v3/`)를 Render Web Service와 Supabase PostgreSQL에 배포하기 위한 설정과 절차를 정리합니다. 로컬 발표 환경(8000/8020/8014/8100/8101)은 그대로 유지합니다.

## 1. 배포 대상 구성

| 구성 | 배포 방식 | 비고 |
|---|---|---|
| 신규 프론트엔드 | `web_v3/` 정적 파일 | `v3_web_server.py`가 서빙. 과거 `web/`, `telescopefish-backend-v3/web/`, `static/`은 배포하지 않음 |
| FastAPI 백엔드 | `telescopefish-backend-v3/server` | `deploy/start_render.sh`가 127.0.0.1 내부 포트에서 실행 |
| 공개 포트 | `v3_web_server.py` | Render의 `$PORT`에 바인딩, `/api/*`를 내부 FastAPI로 프록시 |
| PostgreSQL | Supabase PostgreSQL | `DATABASE_URL`/`MIGRATION_DATABASE_URL`, 스키마 `care_app` |
| CNN-LSTM 참고 추론 | `ml/models/dl/cnn_lstm.onnx`, `ml/experiments/right_foot/models/right_cnn_lstm.onnx` | `onnxruntime` CPU. 실패해도 서비스 계속 |
| 센서 수신 | `POST /api/v1/ingest/batch` | `X-Device-Key` 헤더, Render 서비스 주소의 `/api/v1/ingest/batch` |

- `render.yaml`(Blueprint)과 `deploy/start_render.sh`가 배포 설정입니다.
- `start_render.sh`는 시작 시 ① 마이그레이션 ② 멱등 초기 데이터 준비(`deploy/seed_render.py`) ③ FastAPI ④ 공개 프록시 순으로 실행합니다. 마이그레이션은 `001`~`006` 순서이며 006은 `fall_events` 테이블을 추가하고 이미 적용된 버전은 건너뜁니다.
- `deploy/seed_render.py`는 계정·대상자·보호자·동의·기기 시드, 공공데이터 샘플+RAG 로드, 어르신 B 가상 활동·케이스·추천(검토 대기)을 준비합니다. 이미 검토·신청 기록이 있으면 데모 데이터를 덮어쓰지 않습니다.

## 2. 필요한 계정·승인 (사람이 직접 해야 하는 단계)

다음 두 가지는 에이전트가 대신할 수 없습니다.

1. **Render 로그인/권한**: 이 저장소를 Render에 연결(Blueprint 또는 Web Service 생성). Render API 키/CLI 로그인이 없으면 배포를 실행할 수 없습니다.
2. **Supabase 프로젝트와 연결 문자열**: Supabase 프로젝트의 PostgreSQL 연결 문자열(`DATABASE_URL`, `MIGRATION_DATABASE_URL`)을 Render 환경변수에 입력. 비밀번호는 저장소·문서·프론트엔드에 기록하지 않습니다.

유료 결제가 필요한 플랜은 임의로 선택하지 않습니다. 무료 플랜 범위에서 구성합니다.

## 3. Render 배포 절차

1. Render Dashboard → **New → Blueprint** → 저장소 `https://github.com/bag230458-cloud/walk-care.git` 선택 → `render.yaml` 적용.
2. 환경변수 입력(Render Dashboard → Environment):
   - `DATABASE_URL`, `MIGRATION_DATABASE_URL`: Supabase PostgreSQL 연결 문자열(예: `...pooler.supabase.com:6543/postgres?sslmode=require`). Supabase가 IPv6 전용이면 Session/Transaction pooler 주소를 사용합니다.
   - `SECRET_KEY`: 새로 만든 긴 무작위 문자열(로컬 값 재사용 금지).
   - `DEMO_PASSWORD`: 새로 만든 시연 계정 비밀번호(로컬 시연 비밀번호 재사용 금지).
   - `UNIFIED_DEMO_LOGIN`: 시연 통합 로그인 활성화 여부. `1`이면 활성화, `0` 또는 미설정이면 비활성화. `render.yaml` 기본값은 `1`.
   - `UNIFIED_DEMO_PASSWORD`: 공개 배포용 강한 시연 공통 비밀번호(12자 이상, `admin` 금지). 미설정 시 `DEMO_PASSWORD`를 공통 비밀번호로 사용합니다. 계정 비밀번호와 분리하려면 별도 값으로 설정합니다.
   - `DEVICE_KEYS`: 새로 만든 좌우 기기 키 `SL01-L:<new-left-key>,SL01-R:<new-right-key>`.
   - `DATA_GO_KR_KEY`(선택): 공공데이터포털 인증키. 없으면 포함된 샘플 데이터로 RAG가 동작합니다.
   - `OPENROUTER_API_KEY`, `AGENT_MODEL`(선택): 없으면 규칙 기반 추천으로 동작합니다.
   - `REFRESH_PUBLIC_DATA`: 기본 `0`. 배포 후 실공공데이터 캐시를 갱신하려면 `1`로 두고 재배포하거나 Render Shell에서 갱신합니다.
   - `CARE_APP_SCHEMA=care_app`, `V3_LEGACY_MODEL_DIR=/opt/render/project/src/ml`은 `render.yaml`에 기본값이 있습니다.
3. 배포 로그에서 `[render] validate database environment`, `[render] migrate`, `[render] seed initial data`, `[render] start backend`, `[render] start public web proxy`가 순서대로 성공하고 `GET /api/v1/health`가 `{"ok":true,"db":true}`인지 확인합니다.
   - `deploy/start_render.sh`는 마이그레이션 전에 `deploy/check_db_env.py`로 `DATABASE_URL`과 `MIGRATION_DATABASE_URL`이 **전체 PostgreSQL URI**(`postgresql://...`)이고 미치환 자리표시자(`[YOUR-DATABASE-PASSWORD]`, `<project-ref>` 등)가 없는지 검사합니다. 잘못된 경우 변수 이름과 안전한 안내만 출력하고 즉시 종료합니다.
   - 마이그레이션 CLI(`app.core.migrate`)와 시드(`app.seed`, `deploy/seed_render.py`, `tools/seed_virtual_demo.py`)는 DB 접속 예외 원문·traceback·비밀값을 출력하지 않고 예외 클래스와 안전한 안내만 출력합니다.
   - 회귀시험: `telescopefish-backend-v3/server/.venv/bin/python -m unittest deploy/test_db_env_safety.py -v` (가짜 값만 사용, 16 tests).
4. 배포 주소 예: `https://<service-name>.onrender.com/` — 첫 화면은 `web_v3/index.html`이어야 합니다. (과거 `web/`·`static/`이 아닙니다.)
5. Render Shell에서 필요 시 초기 데이터를 다시 확인:
   ```bash
   python deploy/seed_render.py
   ```
   이미 검토·신청 기록이 있으면 데모 데이터는 보존됩니다.
6. 실공공데이터 캐시 갱신(선택, `DATA_GO_KR_KEY` 필요):
   ```bash
   REFRESH_PUBLIC_DATA=1 python deploy/seed_render.py
   ```
   실패해도 서비스는 샘플 데이터로 계속 동작합니다.

## 4. 배포 환경에서의 로그인

- **로컬 시연 통합 로그인**: `LOCAL_UNIFIED_LOGIN=1`이고 요청 Host가 localhost/127.0.0.1/::1일 때만 아이디 `admin` · 비밀번호 `admin` + 선택한 역할을 해당 대표 계정으로 매핑합니다. 로컬 빠른 로그인 버튼도 이 조건에서만 동작합니다.
- **공개 Render 시연 통합 로그인**: `UNIFIED_DEMO_LOGIN=1`이면 요청 Host와 무관하게 아이디 `admin` + 시연용 공통 비밀번호 + 선택한 역할을 해당 대표 계정으로 매핑합니다. 공통 비밀번호는 `UNIFIED_DEMO_PASSWORD`(12자 이상, `admin` 금지)이며, 미설정 시 `DEMO_PASSWORD`를 사용합니다. `UNIFIED_DEMO_LOGIN=0` 또는 미설정이면 공개 통합 로그인은 비활성화됩니다.
- **공개 환경에서 `admin`/`admin`은 항상 거부됩니다.** 로컬 통합 로그인은 localhost Host에서만 동작하고, 공개 통합 로그인은 `admin` 비밀번호와 약한 공통 비밀번호를 거부합니다. `v3_web_server.py`는 비밀번호를 프론트엔드에 넣지 않으며, 잘못된 비밀번호는 백엔드의 일반 401 응답으로 처리합니다.
- 역할별 매핑: 어르신→`elder2`, 보호자→`guardian1`, 담당 복지사→`worker1`, 시연 관리자→`admin1`. 실제 계정과 역할별 API 권한은 그대로 유지됩니다.
- 기존 시연 계정 아이디(`worker1`, `guardian1~3`, `elder1~2`, `admin1`)와 `DEMO_PASSWORD`를 이용한 직접 로그인도 계속 동작합니다.
- 로컬 시연에서 통합 로그인을 사용하려면 `v3_runtime/env.sh`를 만들고 `./v3_runtime/start_v3_env.sh`로 실행합니다.

## 5. 스마트폰 GPS·아두이노 센서 수신

- **아두이노 센서 수신 주소**: `https://<service-name>.onrender.com/api/v1/ingest/batch` (POST, `X-Device-Key: <기기 키>`, `Content-Type: application/json`). 펌웨어 `secrets.h`의 `SERVER_URL`에 이 주소를 넣습니다. `DEVICE_KEYS`에 등록한 `SL01-L`/`SL01-R` 키와 펌웨어 `DEVICE_KEY`가 같아야 합니다.
- **프록시 인증 헤더 전달 범위**: `v3_web_server.py`는 `X-Device-Key`를 `POST /api/v1/ingest/batch` 경로에만 전달합니다. `/api/v1/health`, `/api/v1/auth/login`, `/api/v1/ingest/batch/extra` 등 다른 경로에는 전달하지 않으며, 프록시·백엔드 로그에도 헤더 값을 남기지 않습니다.
- **임시 환경 검증 결과**: 별도 임시 DB·포트에서 합성 배치로 확인했습니다. 올바른 키 → `200 {"stored": true, "seq": 1, "duplicate": false}`, 잘못된 키 → 401, 키 누락 → 401. 목(mock) 업스트림으로 `X-Device-Key`가 `/api/v1/ingest/batch`에만 도달하고 다른 경로에는 도달하지 않음을 확인했습니다. 검증 후 임시 DB·서버는 삭제·종료했고 발표용 DB와 원본 서버는 유지했습니다.
- **스마트폰 GPS**: v3 위치 API(`PUT /elders/{id}/location-consent`, `POST /elders/{id}/location`)는 어르신 본인·관리자만 사용합니다. 배포 환경에서는 `elder1`(시연자 9) 또는 `elder2`(어르신 B 2)로 로그인해 어르신 화면의 위치 정보 공유 동의 후 현재 위치를 전송합니다. 정확한 좌표는 화면·로그·LLM에 노출하지 않습니다.
- **인증 없는 GPS 시험 서버(`telescopefish-backend-v3/gps/server.py`, 8014)와 기존 개발용 서버(8000/8020/8014/8100/8101)는 Render에 배포하지 않습니다.** 로컬 발표용으로만 유지합니다.

## 6. CNN-LSTM 참고 추론

- `deploy/requirements-render.txt`의 `onnxruntime`을 설치하고, `V3_LEGACY_MODEL_DIR=/opt/render/project/src/ml`로 모델 경로를 지정합니다.
- `app/analysis/reference.py`는 `V3_REFERENCE_MODEL_PYTHON`이 없으면 `sys.executable`(Render Python, onnxruntime 포함)을 사용합니다.
- 모델 파일이 없거나 로딩/추론에 실패하면 `reference_analysis.status="unavailable"`로 표시하고 서비스는 계속 동작합니다. CNN-LSTM 결과는 항상 참고용(`reference_only=true`, `validated_for_recommendation=false`, `rag_eligible=false`)이며 점수·RAG 근거로 사용하지 않습니다.

## 7. 로컬에서 배포 스크립트 검증한 범위

- 깨끗한 로컬 PostgreSQL DB(`hyojasin_render_test`, 검증 후 삭제)에서 `migrate` → `deploy/seed_render.py` → `deploy/start_render.sh`를 실행해 확인했습니다.
  - 마이그레이션 5개 적용, 계정 7·대상자 9·보호자 7·동의 18·기기 2 생성
  - 공공데이터 샘플 134건 로드, RAG 동기화
  - 어르신 B 가상 30일·케이스 1·추천 14개(검토 대기) 생성
  - `GET /api/v1/health` 200, 로그인 6개 계정 성공, `/cases`·`/cases/{id}/recommendations`·`/elders/2/score`(50~65점)·`/welfare/services`·`/elders/9/live`(미수신) 응답 확인
  - `ml/models/dl/cnn_lstm.onnx`·`right_cnn_lstm.onnx` CPU 추론 워커 실행 성공(합성 0 입력)
  - 브라우저에서 `web_v3` 로그인(하드코딩 비밀번호 없음)·복지사 오늘/검토·보호자1 화면 확인
- **미검증**: 실제 Render 배포·HTTPS 공개 주소·Supabase 실제 연결·실제 스마트폰 GPS·실제 ESP32 수신·Render에서의 onnxruntime 로딩은 Render 계정/API 키와 Supabase 연결 문자열이 없어 이 저장소 작업에서 실행하지 못했습니다. 위 절차로 배포한 뒤 확인해야 합니다.
