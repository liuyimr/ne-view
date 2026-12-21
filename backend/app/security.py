"""轻量 Token 鉴权：HMAC-SHA256 签名，无额外依赖，重启后仍有效（密钥落盘）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from .config import SECRET, TOKEN_TTL


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def make_token(user: dict, ttl: int | None = None) -> str:
    """带用户 ID / 凭据版本的签名令牌；删除账号、改密或改角色后可立即失效。"""
    payload = {
        "u": user["username"], "r": user.get("role", "operator"),
        "uid": int(user.get("id") or 0), "v": int(user.get("token_version") or 0),
        "exp": int(time.time()) + int(ttl or TOKEN_TTL),
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(SECRET, body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(sig)}"


def verify_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(SECRET, body.encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(sig), expected):
            return None
        payload = json.loads(_unb64(body))
    except Exception:                       # noqa: BLE001
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload