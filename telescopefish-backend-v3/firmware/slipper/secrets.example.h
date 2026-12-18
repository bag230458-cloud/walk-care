#pragma once

// secrets.example.h를 복사해 같은 폴더에 secrets.h를 만들고 값을 채운다.
// secrets*.h는 .gitignore에 의해 제외된다. 실제 Wi-Fi 비밀번호·기기 키를 git에 올리지 않는다.
// 8014 시험 서버·8101 v3와 같은 키로 양발 설정을 만들려면 Farming 루트에서:
//   source v3_runtime/env.sh
//   .venv/bin/python telescopefish-backend-v3/gps/tools/sync_device_config.py --ip "$(ipconfig getifaddr en0)" --port 8014
// 이 스크립트는 secrets.left.h / secrets.right.h / secrets.h를 만들고 비밀값은 출력하지 않는다.
//
// 좌우 슬리퍼는 같은 펌웨어를 쓰고, 이 파일의 값만 다르게 한다.
//   왼발: DEVICE_ID "SL01-L", SIDE 'L'
//   오른발: DEVICE_ID "SL01-R", SIDE 'R'

// 2.4GHz 휴대폰 핫스팟의 SSID와 비밀번호
#define WIFI_SSID ""
#define WIFI_PASS ""

// v3 API의 전체 엔드포인트. 기본 주소가 https://<서비스>.onrender.com/api/v1 이면:
//   https://<서비스>.onrender.com/api/v1/ingest/batch
// 로컬 노트북 시험 예:
//   http://192.168.0.10:8014/api/v1/ingest/batch
#define SERVER_URL "http://192.168.0.10:8014/api/v1/ingest/batch"

// 서버 devices.device_id와 정확히 같아야 한다. 예: SL01-L, SL01-R
#define DEVICE_ID "SL01-L"
// 'L' 또는 'R' (서버 devices.side와 같아야 함)
#define SIDE 'L'
// 서버에 등록한 기기 키. HTTP 헤더 X-Device-Key로만 보낸다. 시리얼에 출력하지 않는다.
#define DEVICE_KEY ""

// https:// 배포 서버의 루트 CA 인증서(PEM). 예:
// #define ROOT_CA "-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----\n"
// 비워 두면 https에서 인증서 검증을 끄고 부팅할 때마다 경고한다. 배포 시에는 반드시 채운다.
#define ROOT_CA ""
