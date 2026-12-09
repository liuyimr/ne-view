"""全局配置。所有路径相对项目根目录，便于整包拷贝部署。"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]          # ned-dashboard/
DATA_DIR = Path(os.environ.get("NED_DATA_DIR") or (BASE_DIR / "data"))
WEB_DIR = Path(os.environ.get("NED_WEB_DIR") or (BASE_DIR / "web"))
DB_PATH = DATA_DIR / "ned.db"
SECRET_FILE = DATA_DIR / "secret.key"

HOST = os.environ.get("NED_HOST", "0.0.0.0")
PORT = int(os.environ.get("NED_PORT", "8000"))
TOKEN_TTL = int(os.environ.get("NED_TOKEN_TTL", str(60 * 60 * 24)))   # 24h

DATA_DIR.mkdir(parents=True, exist_ok=True)


def secret_key() -> bytes:
    if SECRET_FILE.exists():
        return SECRET_FILE.read_bytes()
    key = secrets.token_bytes(32)
    SECRET_FILE.write_bytes(key)
    return key


SECRET = secret_key()