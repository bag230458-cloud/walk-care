from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from typing import Any

from fastapi import Depends, Header

from app.core.config import get_settings
from app.core.db import get_conn
from app.core.errors import ApiError

# Device authentication is separate from user Bearer tokens.
DEVICE_KEY_HEADER = "X-Device-Key"

TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60
ROLES = {"worker", "guardian", "elder", "admin"}

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 64
_SALT_BYTES = 16
_BEARER_RE = re.compile(r"^Bearer\s+(\S+)$", re.IGNORECASE)


def _derive(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen)


def hash_password(password: str) -> str:
    salt = os.urandom(_SALT_BYTES)
    digest = _derive(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _SCRYPT_DKLEN)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    try:
        parts = stored_hash.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        if n <= 0 or r <= 0 or p <= 0 or n > 2**18 or r > 32 or p > 16:
            return False
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        digest = _derive(password, salt, n, r, p, len(expected))
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


DUMMY_PASSWORD_HASH = hash_password("b01-dummy-password-not-used")


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def encode_token(
    user_id: int,
    role: str,
    *,
    ttl_seconds: int = TOKEN_TTL_SECONDS,
    now: float | None = None,
) -> str:
    settings = get_settings()
    issued = int(time.time() if now is None else now)
    payload = {"uid": int(user_id), "role": role, "exp": issued + int(ttl_seconds)}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = _b64encode(raw)
    signature = hmac.new(settings.secret_key.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64encode(signature)}"


def decode_token(token: str) -> dict[str, Any]:
    try:
        if not isinstance(token, str) or token.count(".") != 1:
            raise ValueError
        body, sig_text = token.split(".", 1)
        if not body or not sig_text:
            raise ValueError
        if _b64encode(_b64decode(body)) != body or _b64encode(_b64decode(sig_text)) != sig_text:
            raise ValueError
        signature = _b64decode(sig_text)
        expected = hmac.new(
            get_settings().secret_key.encode("utf-8"), body.encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        payload = json.loads(_b64decode(body).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
        uid = payload.get("uid")
        role = payload.get("role")
        exp = payload.get("exp")
        if not isinstance(uid, int) or uid <= 0 or role not in ROLES or not isinstance(exp, int):
            raise ValueError
        if exp <= int(time.time()):
            raise ValueError
        return payload
    except Exception as exc:
        raise ApiError("UNAUTHORIZED", "인증 토큰이 유효하지 않습니다") from exc


def authenticate_token(conn: Any, token: str) -> dict[str, Any]:
    payload = decode_token(token)
    user = conn.execute(
        "SELECT id, role, username, display_name FROM users WHERE id = %s",
        (payload["uid"],),
    ).fetchone()
    if user is None or user["role"] != payload["role"]:
        raise ApiError("UNAUTHORIZED", "인증 토큰이 유효하지 않습니다")
    return user


def get_current_user(conn: Any, authorization: str | None) -> dict[str, Any]:
    if not authorization:
        raise ApiError("UNAUTHORIZED", "로그인이 필요합니다")
    match = _BEARER_RE.fullmatch(authorization.strip())
    if not match:
        raise ApiError("UNAUTHORIZED", "로그인이 필요합니다")
    return authenticate_token(conn, match.group(1))


def require(*roles: str):
    def dependency(
        conn=Depends(get_conn),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ):
        user = get_current_user(conn, authorization)
        if roles and user["role"] not in roles:
            raise ApiError("FORBIDDEN", "이 역할에서는 사용할 수 없습니다")
        return user

    return dependency


def hash_device_key(device_key: str) -> str:
    return hashlib.sha256(device_key.encode("utf-8")).hexdigest()


def verify_device_key(conn: Any, device_id: str, device_key: str | None) -> dict[str, Any]:
    """Authenticate a slipper device with X-Device-Key; never accepts a user token."""
    if not device_id or not device_key:
        raise ApiError("UNAUTHORIZED", "기기 인증에 실패했습니다")
    device = conn.execute(
        "SELECT device_id, elder_id, side, key_hash FROM devices WHERE device_id = %s",
        (device_id,),
    ).fetchone()
    candidate = hash_device_key(device_key)
    expected = device["key_hash"] if device is not None else "0" * 64
    if device is None or not hmac.compare_digest(candidate, expected):
        raise ApiError("UNAUTHORIZED", "기기 인증에 실패했습니다")
    return device
