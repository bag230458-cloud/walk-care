# P14b. 화면 기초 보완

앞 작업(P14)에서 이어서 두 가지만 고친다. 다른 것은 바꾸지 않는다.

## 1. `npm test`가 모든 Node 22에서 돌게 한다

배포판(Debian·Ubuntu)의 Node는 TypeScript를 바로 읽지 못해 `node --test test/*.test.ts`가 실패한다. 이미 있는 Vite로 시험 파일을 먼저 묶고 그 결과를 돌린다. 새 패키지를 넣지 않는다.

- `package.json`의 `test`: `vite build --ssr test/mock.test.ts --outDir node_modules/.gait-test --emptyOutDir --logLevel warn && node --test node_modules/.gait-test/*.js`
- 시험이 `docs/`나 `data/`의 파일을 읽을 때 `import.meta.url`을 기준으로 삼았다면 묶은 뒤 위치가 달라진다. `process.cwd()`(`web/`)를 기준으로 바꾼다.
- 묶은 결과에 `public/`이 복사되지 않게 한다(`build.copyPublicDir`).
- **이 컴퓨터에 원래 있는 `node`(`/usr/bin/node`)로** `npm test`와 `TZ=America/New_York npm test`를 돌려 통과하는지 확인한다.

## 2. 종결 이유를 응답에 넣는다

`GET /cases` 항목과 `GET /cases/{id}`에 `outcome`(`linked`, `stable`, `declined`, 없으면 `null`)과 `closed_at`(종결하지 않았으면 `null`)을 더한다. 오탐이나 필요 없음으로 상담을 저장해 닫힌 케이스는 `outcome: null`이고 `closed_at`은 있다. `types.ts`, `mock.ts`, 시험 8번을 함께 고친다.

## 확인

`npm run build`, `npm test`, `TZ=America/New_York npm test`가 `/usr/bin/node`로 모두 통과해야 한다. 실제 출력의 끝부분을 보고한다.
