# 00. 서버 뼈대

- **목표**: 모든 서버 작업이 같은 구조 위에서 동시에 시작할 수 있게 한다.
- **먼저 끝나야 할 작업**: 없음
- **모델**: Sonnet 5.5 (구조를 정하는 작업)
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/api-db-spec.md`의 "개요와 공통 규칙", "경로 목록"(`/auth/login`, `/me`), "DB 스키마" 전체, "분류와 후보 형식"의 `cases` 컬럼 추가
  - `docs/features/01-common.md`의 A1, A2(토큰 7일)
- **수정 가능**: `server/**`, 루트 `.gitignore`

## 만들 것

1. `server/app/main.py`: `/api/v1` 아래에 각 모듈의 `router.py`를 자동 등록. `jobs.py`의 주기 작업 실행. 서버가 켜진 직후에도 주기 작업을 한 번 돌린다. `GET /api/v1/health`.
2. `server/app/core/`: 설정, DB 연결, 오류 형식, 로그인 토큰, 동의, 접근 기록, 시간 함수.
3. `server/migrations/001_init.sql`: 테이블 24개와 제약. 서버를 켤 때 아직 적용하지 않은 파일만 순서대로 적용한다. 명세의 컬럼 외에 다음을 더한다.
   - `cases.facts` jsonb, `cases.need_type` text null (명세 본문에 있음)
4. 모듈 폴더와 빈 `service.py`: `auth`, `ingest`, `analysis`, `replay`, `welfare`, `agent`, `elders`, `cases`, `consults`, `notifications`, `demo`. 약속한 함수는 이름과 인자를 맞춰 로그만 남기게 둔다.
5. `POST /auth/login`, `GET /me`.
6. `server/app/seed.py`: 시연 계정(역할 4종)과 어르신 A~H의 기본 정보, 동의. 여러 번 실행해도 결과가 같다. 비밀번호는 환경변수 `DEMO_PASSWORD`에서 읽는다.
7. `server/tests/conftest.py`: 테스트마다 임시 스키마를 만들고 끝나면 지운다. 역할별 로그인 도우미를 둔다.
8. 배포본에서 `web/dist`가 있으면 같은 주소로 화면을 제공한다. `/worker/elders` 같은 화면 주소를 새로고침해도 열려야 한다.
9. `server/requirements.txt`(버전 고정. `numpy`, `httpx`, `pywebpush` 포함), `server/.env.example`(이름만), 루트 `.gitignore`(`.env`, `*.pdf`, `*.hwp`, `secrets.h`, `__pycache__`, `.venv`).

서버 프로세스는 1개로 실행한다. 실시간 값과 재생 상태를 메모리에 두기 때문이다.

## 하지 않을 것

다른 모듈의 실제 기능, 화면 수정, 배포.

## 확인

```bash
cd server && python -m pytest -q
```

- [ ] 빈 DB에서 서버가 켜지고 테이블 24개가 생긴다. 두 번 켜도 오류가 없다.
- [ ] 네 역할이 로그인되고, 틀린 비밀번호와 없는 아이디가 같은 문구의 401을 준다.
- [ ] 보호자 토큰으로 `worker` 전용 경로를 부르면 403이 온다.
- [ ] 모든 오류가 `{"error": {...}}` 형식이다. FastAPI의 기본 422도 400 `VALIDATION`으로 바뀐다.
- [ ] 폴더에 `router.py`를 추가하면 `main.py`를 고치지 않아도 경로가 생긴다.
