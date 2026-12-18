# 04. 재생과 히트맵

- **목표**: 공개 인솔 기록을 슬리퍼 입력처럼 재생하고, 발바닥 압력 히트맵을 준다. 슬리퍼 수신이 안 될 때의 예비 수단이다.
- **먼저 끝나야 할 작업**: 00, 02, 03
- **사람이 준비할 것**: Zenodo 19662017 기록을 리포 밖에 내려받아 폴더 경로를 알려 준다.
- **모델**: DeepSeek V4.1 Flash 1214
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/api-db-spec.md`의 "POST /replay/start", `/replay/status`, `/replay/stop`, `/heatmap` 응답
  - `docs/features/10-admin-demo.md`의 J3, `docs/features/03-worker-detail.md`의 C4
- **수정 가능**: `server/app/replay/**`, `server/tests/test_replay.py`, `data/build_replay.py`, `data/replay/**`

## 만들 것

1. `data/build_replay.py`: 원본 기록에서 시연에 쓸 참여자의 구간만 뽑아 작은 파일로 만든다. 센서 위치, 좌우, 앞뒤 방향은 자료 설명서를 보고 정하고, 확인하지 못했으면 멈추고 알린다.
2. `POST /replay/start`, `POST /replay/stop`, `GET /replay/status`. 자료를 50Hz 1초 묶음으로 바꿔 `process_batch(source="replay")`에 넣는다.
3. 기록 시각: 재생이 끝나는 순간이 현재 시각이 되도록 시작 시각을 앞당긴다. 배속을 높여도 미래 시각이 생기지 않아야 한다.
4. `GET /elders/{id}/heatmap`.

## 하지 않을 것

관리자 화면, PMData 처리(07에서 다룸).

## 확인

```bash
cd server && python -m pytest tests/test_replay.py -q
```

- [ ] 재생하면 `source: "replay"`인 걸음 수와 `/live` 값이 움직인다.
- [ ] 같은 대상자의 슬리퍼 기록은 바뀌지 않는다.
- [ ] 재생 중에 다시 시작하거나 다른 참여자를 같은 대상자에 넣으면 409다.
- [ ] 재생 중이 아닐 때 멈춰도 200이다.
- [ ] 히트맵 프레임 값이 0~1이고 응답에 자료 이름과 참여자 번호가 있다.
