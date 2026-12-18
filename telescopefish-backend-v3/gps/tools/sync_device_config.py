#!/usr/bin/env python3
"""양발 펌웨어 secrets 헤더를 현재 LAN IP·v3/8014 DEVICE_KEYS에 맞춰 동기화한다.

- 비밀값(키·Wi-Fi 비밀번호)은 화면에 출력하지 않는다. 파일 권한은 600.
- 실행(환경변수 DEVICE_KEYS가 필요하므로 v3_runtime/env.sh를 source):
    source v3_runtime/env.sh
    .venv/bin/python telescopefish-backend-v3/gps/tools/sync_device_config.py --ip "$(ipconfig getifaddr en0)"
- 생성 파일: firmware/slipper/secrets.left.h, secrets.right.h, secrets.h(=왼발 기본)
- 오른발 보드 업로드 전에는 secrets.right.h를 secrets.h로 복사한다(둘 다 gitignore 대상).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT.parent / "firmware" / "slipper"
SECRETS = FIRMWARE / "secrets.h"


def extract_literal(text: str, name: str) -> str:
    m = re.search(r"(?m)^#define\s+" + re.escape(name) + r"\s+(\"(?:\\.|[^\"\\])*\")", text)
    if not m:
        raise SystemExit(f"secrets.h에서 {name} 문자열을 찾지 못했습니다")
    return m.group(1)


def parse_device_keys(raw: str) -> dict[str, str]:
    keys: dict[str, str] = {}
    for item in raw.split(","):
        if ":" not in item:
            continue
        device_id, key = item.split(":", 1)
        device_id, key = device_id.strip(), key.strip()
        if device_id and key:
            keys[device_id] = key
    return keys


def render(ssid: str, password: str, root_ca: str, server_url: str, device_id: str, side: str, device_key: str) -> str:
    return "\n".join([
        "#pragma once",
        "",
        "// sync_device_config.py가 생성한 로컬 전용 설정. git·압축 배포본에 포함하지 않는다.",
        f"#define WIFI_SSID {ssid}",
        f"#define WIFI_PASS {password}",
        f'#define SERVER_URL "{server_url}"',
        f'#define DEVICE_ID "{device_id}"',
        f"#define SIDE '{side}'",
        f'#define DEVICE_KEY "{device_key}"',
        f"#define ROOT_CA {root_ca}",
        "",
    ])


def main() -> int:
    ap = argparse.ArgumentParser(description="양발 펌웨어 secrets 헤더를 현재 LAN IP와 수신 서버 키에 맞춤")
    ap.add_argument("--ip", default=None, help="노트북 LAN IP(생략 시 ipconfig getifaddr en0)")
    ap.add_argument("--port", type=int, default=8014)
    ap.add_argument("--secrets-dir", default=str(FIRMWARE))
    args = ap.parse_args()
    sdir = Path(args.secrets_dir)
    base = sdir / "secrets.h"
    if not base.is_file():
        print("firmware/slipper/secrets.h 기본 파일이 없습니다", file=sys.stderr)
        return 2
    ip = args.ip or (subprocess.run(["ipconfig", "getifaddr", "en0"], capture_output=True, text=True).stdout.strip() or "")
    if not re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", ip):
        print("노트북 LAN IP를 확인하지 못했습니다. 핫스팟 연결 후 --ip 또는 ipconfig getifaddr en0 값을 넣으세요", file=sys.stderr)
        return 2
    raw_keys = os.environ.get("DEVICE_KEYS", "")
    keys = parse_device_keys(raw_keys)
    if "SL01-L" not in keys or "SL01-R" not in keys:
        print("환경변수 DEVICE_KEYS에 SL01-L·SL01-R 키가 필요합니다(v3_runtime/env.sh source)", file=sys.stderr)
        return 2
    text = base.read_text(encoding="utf-8")
    ssid = extract_literal(text, "WIFI_SSID")
    password = extract_literal(text, "WIFI_PASS")
    root_ca = extract_literal(text, "ROOT_CA")
    server_url = f"http://{ip}:{args.port}/api/v1/ingest/batch"
    outputs = {
        "left": render(ssid, password, root_ca, server_url, "SL01-L", "L", keys["SL01-L"]),
        "right": render(ssid, password, root_ca, server_url, "SL01-R", "R", keys["SL01-R"]),
    }
    left_path = sdir / "secrets.left.h"
    right_path = sdir / "secrets.right.h"
    for path, content in ((left_path, outputs["left"]), (right_path, outputs["right"]), (base, outputs["left"])):
        path.write_text(content, encoding="utf-8")
        os.chmod(path, 0o600)
    # 비밀값 대신 생성 파일을 다시 읽어 일치 여부만 보고한다.
    def check(path: Path, device_id: str, side: str) -> dict:
        text = path.read_text(encoding="utf-8")
        key = extract_literal(text, "DEVICE_KEY").strip('"')
        url = extract_literal(text, "SERVER_URL").strip('"')
        return {
            "device_id_ok": f'"{device_id}"' in extract_literal(text, "DEVICE_ID"),
            "side_ok": f"'{side}'" in text,
            "key_matches_env": hashlib.sha256(key.encode()).hexdigest() == hashlib.sha256(keys[device_id].encode()).hexdigest(),
            "url_ok": url == server_url,
            "mode_600": (path.stat().st_mode & 0o777) == 0o600,
        }

    summary = {
        "lan_ip": ip, "port": args.port, "server_url_scheme": "http",
        "files": [str(left_path), str(right_path), str(base)],
        "devices": {
            "left": {"device_id": "SL01-L", "side": "L", **check(left_path, "SL01-L", "L")},
            "right": {"device_id": "SL01-R", "side": "R", **check(right_path, "SL01-R", "R")},
            "base": {"device_id": "SL01-L", "side": "L", **check(base, "SL01-L", "L")},
        },
        "note": "secrets.left.h/right.h는 gitignore 대상입니다. 오른발 업로드 전 secrets.right.h를 secrets.h로 복사하세요.",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all(d["key_matches_env"] and d["url_ok"] and d["mode_600"] for d in summary["devices"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
