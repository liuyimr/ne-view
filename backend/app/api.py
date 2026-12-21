"""REST 接口层。读写分离：看板类只读接口开放，配置类写接口需登录。"""
from __future__ import annotations

import csv
import io
import json
import os
import platform
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import calc, db, engine, events, notify, tagio, templates, wizard
from . import scripts as scripting
from .config import DATA_DIR, DB_PATH, TOKEN_TTL
from .drivers import DriverError, TYPE_OPTIONS, TagError, create_driver, driver_meta
from .drivers.addr import normalize_siemens
from .drivers.simulator import parse_spec as parse_simulator_spec
from .security import make_token, verify_token

router = APIRouter(prefix="/api")
START_TS = time.time()
APP_VERSION = "1.6.0"

# 角色：管理员（全部 + 用户管理）、工程师（配置 + 调试 + 写值）、操作员（只看 + 写值）
ROLE_NAMES = {"admin": "管理员", "engineer": "工程师", "operator": "操作员"}
ROLE_KEYS = tuple(ROLE_NAMES)

TAG_COLUMNS = [
    "name", "address", "kind", "expr", "data_type", "word_order", "scale", "offset", "decimals", "unit",
    "length", "writable", "write_roles", "record", "sim", "alarm_enabled", "alarm_hihi",
    "alarm_high", "alarm_low", "alarm_lolo", "alarm_delay", "alarm_deadband", "sort",
]


def _norm_address(device_id: int, address: str) -> str:
    """按设备驱动规范化地址：S7-200 SMART 的 V 区写法统一存成 DB1.*。"""
    dev = db.one("SELECT driver FROM devices WHERE id=?", (device_id,))
    if dev and dev.get("driver") == "siemens_s7":
        return normalize_siemens(address)
    return str(address or "").strip()


def _validate_device_address(device_id: int, address: str) -> None:
    """保存时拦截明确无效的地址，避免模拟器把 Modbus 地址静默降级成随机数。"""
    dev = db.one("SELECT driver FROM devices WHERE id=?", (device_id,))
    if dev and dev.get("driver") == "simulator":
        try:
            parse_simulator_spec(address)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"模拟地址无效：{exc}") from exc


def _checked_address(device_id: int, address: str) -> str:
    value = _norm_address(device_id, address)
    _validate_device_address(device_id, value)
    return value


# ------------------------------------------------------------------ 鉴权
def _user_from_token(raw: str | None) -> dict | None:
    """校验签名后再次核对用户与凭据版本，删除账号/改密/改角色会立即撤销旧令牌。"""
    payload = verify_token(raw)
    if not payload:
        return None
    try:
        uid = int(payload.get("uid") or 0)
    except (TypeError, ValueError):
        return None
    if uid <= 0:
        return None
    row = db.one("SELECT id, username, role, token_version FROM users WHERE id=?", (uid,))
    if not row:
        return None
    if (row["username"] != payload.get("u") or row["role"] != payload.get("r")
            or int(row.get("token_version") or 0) != int(payload.get("v") or 0)):
        return None
    payload["r"] = row["role"]
    return payload


def current_user(authorization: str | None = Header(default=None),
                 token: str | None = Query(default=None)) -> dict:
    raw = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    raw = raw or token
    payload = _user_from_token(raw)
    if not payload:
        raise HTTPException(status_code=401, detail="登录已过期或账号凭据已变更，请重新登录")
    return payload


def role_of(user: dict | None) -> str:
    return ((user or {}).get("r") or "operator").strip() or "operator"


def require_config(user: dict = Depends(current_user)) -> dict:
    """配置类操作：工程师 / 管理员。操作员只能看和写值。"""
    if role_of(user) not in ("admin", "engineer"):
        raise HTTPException(status_code=403, detail="当前账号没有配置权限，请用工程师或管理员登录")
    return user


def require_admin(user: dict = Depends(current_user)) -> dict:
    if role_of(user) != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理账号")
    return user


def optional_user(authorization: str | None = Header(default=None),
                  token: str | None = Query(default=None)) -> dict | None:
    """大屏既要支持匿名访问，又要能识别登录用户做整屏权限过滤，所以这里不抛 401。"""
    raw = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    raw = raw or token
    return _user_from_token(raw)


def _screen_roles(row: dict) -> list[str]:
    return [p for p in str((row or {}).get("allowed_roles") or "").split(",") if p]


def _screen_visible(row: dict, user: dict | None) -> bool:
    """整屏可见角色：空表示公开；管理员始终可见；其余按角色名单。"""
    roles = _screen_roles(row)
    if not roles:
        return True
    role = role_of(user)
    if role == "admin":
        return True
    return role in roles


def _can_manage_screens(user: dict | None) -> bool:
    """配置角色（工程师/管理员）不受整屏可见性限制，否则编辑器会看不到自己负责的屏。"""
    return role_of(user) in ("admin", "engineer")


# ------------------------------------------------------------------ 模型
class LoginIn(BaseModel):
    username: str
    password: str
    days: int = 0          # >0 时签发长有效期令牌（大屏一体机用，最长 365 天）


class PasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


class DeviceIn(BaseModel):
    name: str
    driver: str
    config: dict[str, Any] = {}
    poll_interval: float = 1.0
    enabled: bool = True


class TagIn(BaseModel):
    device_id: int | None = None
    name: str
    address: str = ""
    kind: str = "device"              # device = 真实设备点位，virtual = 计算点位
    expr: str = ""
    data_type: str = "auto"
    word_order: str = "auto"
    scale: float = 1
    offset: float = 0
    decimals: int = 2
    unit: str = ""
    length: int = 0
    writable: bool = False
    write_roles: str = ""
    record: bool = True
    sim: str = ""
    alarm_enabled: bool = True
    alarm_hihi: float | None = None
    alarm_high: float | None = None
    alarm_low: float | None = None
    alarm_lolo: float | None = None
    alarm_delay: int = 0
    alarm_deadband: float = 0
    sort: int = 0


class BatchTagsIn(BaseModel):
    device_id: int
    text: str


class ExprIn(BaseModel):
    expr: str = ""
    exclude_id: int | None = None


class CsvIn(BaseModel):
    csv: str = ""
    device_id: int | None = None
    mode: str = "append"          # append 只新增 / update 同名覆盖
    dry_run: bool = False


class TagTemplateIn(BaseModel):
    name: str
    kind: str = "tags"            # tags 只存点位 / device 连驱动配置一起存
    device_id: int | None = None
    note: str = ""
    tag_ids: list[int] = []


class TagTemplateApplyIn(BaseModel):
    device_id: int | None = None
    name_prefix: str = ""
    address_from: str = ""
    address_to: str = ""
    new_device_name: str = ""     # 填了就按模板里的驱动新建一台设备再导入


class WidgetIn(BaseModel):
    screen_id: int = 1
    type: str
    title: str = ""
    subtitle: str = ""
    tags: list[int] = []
    options: dict[str, Any] = {}
    x: int = 0
    y: int = 0
    w: int = 3
    h: int = 2
    px_x: int | None = None
    px_y: int | None = None
    px_w: int | None = None
    px_h: int | None = None
    z: int = 0
    locked: bool = False
    hidden: bool = False
    group_id: str = ""
    sort: int = 0


class UserIn(BaseModel):
    username: str
    password: str = ""
    role: str = "operator"


class UserEditIn(BaseModel):
    password: str = ""
    role: str = ""


class TemplateIn(BaseModel):
    template: str
    name: str = ""
    title: str = ""
    bind: bool = True


class ScreenIn(BaseModel):
    name: str = "主屏"
    title: str = ""
    subtitle: str = ""
    options: dict[str, Any] = {}
    sort: int = 0
    allowed_roles: str | None = None      # None = 不改（老客户端保存时不会误清空整屏权限）


class SettingsIn(BaseModel):
    values: dict[str, str]


class WriteIn(BaseModel):
    value: Any


class PulseIn(BaseModel):
    """点动：先写 value，ms 毫秒后自动写 0，由服务端执行，浏览器关掉也不会卡在 1。"""
    value: Any = 1
    ms: int = 800


class WizardIn(BaseModel):
    template_id: str
    device_ids: list[int] = []
    name: str = ""
    title: str = ""
    subtitle: str | None = None


class SpecIn(BaseModel):
    spec: dict
    device_ids: list[int] = []
    dry_run: bool = False


class ScriptIn(BaseModel):
    name: str
    description: str = ""
    trigger: str = "timer"
    interval_sec: int = 60
    tag_id: int | None = None
    edge: str = "any"
    code: str = ""
    enabled: bool = True
    sort: int = 0


class ScriptRunIn(BaseModel):
    apply: bool = False


class CodeIn(BaseModel):
    code: str = ""


class LayoutIn(BaseModel):
    items: list[dict] = []


# ------------------------------------------------------------------ 工具
def _device_out(row: dict) -> dict:
    out = dict(row)
    try:
        out["config"] = json.loads(row.get("config") or "{}")
    except json.JSONDecodeError:
        out["config"] = {}
    out["enabled"] = bool(row.get("enabled"))
    return out


def _tag_out(row: dict) -> dict:
    out = dict(row)
    for key in ("writable", "record", "alarm_enabled"):
        out[key] = bool(row.get(key))
    out["write_roles"] = str(row.get("write_roles") or "")
    out["kind"] = str(row.get("kind") or "device")
    out["expr"] = str(row.get("expr") or "")
    return out


def _widget_out(row: dict) -> dict:
    out = dict(row)
    try:
        out["tags"] = json.loads(row.get("tags") or "[]")
    except json.JSONDecodeError:
        out["tags"] = []
    try:
        out["options"] = json.loads(row.get("options") or "{}")
    except json.JSONDecodeError:
        out["options"] = {}
    if not (row.get("px_w") or 0) or not (row.get("px_h") or 0):
        px = db.px_from_grid(row.get("x") or 0, row.get("y") or 0,
                             max(1, row.get("w") or 3), max(1, row.get("h") or 2))
        out["px_x"], out["px_y"], out["px_w"], out["px_h"] = px
    out["px_x"] = int(out.get("px_x") or 0)
    out["px_y"] = int(out.get("px_y") or 0)
    out["px_w"] = int(out.get("px_w") or 240)
    out["px_h"] = int(out.get("px_h") or 130)
    out["z"] = int(row.get("z") or 0)
    out["locked"] = bool(row.get("locked"))
    out["hidden"] = bool(row.get("hidden"))
    out["group_id"] = row.get("group_id") or ""
    return out


def _client_ip(request: Request | None) -> str:
    if request is None:
        return ""
    try:
        fwd = request.headers.get("x-forwarded-for") or ""
        if fwd:
            return fwd.split(",")[0].strip()
        return request.client.host if request.client else ""
    except Exception:                       # noqa: BLE001
        return ""


def _bump_layout() -> int:
    """画面配置版本 +1；大屏通过 WebSocket 快照发现变化后自动重新加载。"""
    try:
        current = int(db.get_setting("layout_version", "0") or 0)
    except (TypeError, ValueError):
        current = 0
    version = current + 1
    db.set_setting("layout_version", str(version))
    return version


def _refresh_runtime(device_id: int) -> None:
    try:
        engine.runtime.reload_device(device_id)
        # 设备改名会让表达式里的「设备名.点位名」失效，计算点位要重新解析
        engine.runtime.reload_calc()
    except Exception:                       # noqa: BLE001
        pass


# ------------------------------------------------------------------ 登录
@router.post("/login")
def login(body: LoginIn, request: Request):
    user = db.one("SELECT * FROM users WHERE username=?", (body.username.strip(),))
    if not user or not db.verify_password(body.password, user["password_hash"], user["salt"]):
        db.oplog(kind="login", username=body.username.strip(), ok=False,
                 message="用户名或密码错误", ip=_client_ip(request))
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    days = max(0, min(int(body.days or 0), 365))
    ttl = days * 86400 if days else TOKEN_TTL
    now = int(time.time())
    db.execute("UPDATE users SET last_login=? WHERE id=?", (now, user["id"]))
    db.oplog(kind="login", username=user["username"], ok=True,
             message=f"登录成功（有效期 {ttl // 3600} 小时）", ip=_client_ip(request))
    return {
        "token": make_token(user, ttl=ttl),
        "username": user["username"],
        "role": user["role"],
        "expires_in": ttl,
        "default_password": user["username"] == "admin" and body.password == "admin123",
    }


@router.get("/me")
def me(user: dict = Depends(current_user)):
    role = role_of(user)
    return {"username": user["u"], "role": role, "role_name": ROLE_NAMES.get(role, role),
            "can_config": role in ("admin", "engineer"), "can_admin": role == "admin"}


@router.post("/password")
def change_password(body: PasswordIn, user: dict = Depends(current_user)):
    row = db.one("SELECT * FROM users WHERE username=?", (user["u"],))
    if not row or not db.verify_password(body.old_password, row["password_hash"], row["salt"]):
        raise HTTPException(status_code=400, detail="原密码不正确")
    pw, salt = db.hash_password(body.new_password)
    db.execute("UPDATE users SET password_hash=?, salt=?, token_version=token_version+1 WHERE id=?",
               (pw, salt, row["id"]))
    return {"ok": True, "relogin": True}


# ------------------------------------------------------------------ 账号与角色
def _user_count_admins() -> int:
    return int((db.one("SELECT COUNT(*) AS c FROM users WHERE role='admin'") or {}).get("c", 0))


@router.get("/users")
def list_users(user: dict = Depends(require_admin)):
    rows = db.query("SELECT id, username, role, created_at, last_login FROM users ORDER BY id")
    for row in rows:
        row["role_name"] = ROLE_NAMES.get(row["role"], row["role"])
        row["is_self"] = row["username"] == user["u"]
    return {
        "users": rows,
        "roles": [
            {"key": "admin", "name": "管理员", "desc": "全部权限，含账号管理"},
            {"key": "engineer", "name": "工程师", "desc": "改设备/点位/画面/设置，可写值"},
            {"key": "operator", "name": "操作员", "desc": "只读配置，可在大屏写值"},
        ],
    }


@router.post("/users")
def create_user(body: UserIn, user: dict = Depends(require_admin)):
    name = body.username.strip()
    if len(name) < 3:
        raise HTTPException(status_code=400, detail="用户名至少 3 个字符")
    if len(body.password or "") < 6:
        raise HTTPException(status_code=400, detail="密码至少 6 位")
    if body.role not in ROLE_KEYS:
        raise HTTPException(status_code=400, detail="角色不存在")
    if db.one("SELECT id FROM users WHERE username=?", (name,)):
        raise HTTPException(status_code=400, detail="用户名已存在")
    pw, salt = db.hash_password(body.password)
    uid = db.execute(
        "INSERT INTO users(username, password_hash, salt, role, created_at) VALUES(?,?,?,?,?)",
        (name, pw, salt, body.role, int(time.time())),
    )
    db.oplog(kind="user", username=user["u"], ok=True, message=f"新增账号 {name}（{ROLE_NAMES[body.role]}）")
    return {"id": uid}


@router.put("/users/{user_id}")
def update_user(user_id: int, body: UserEditIn, user: dict = Depends(require_admin)):
    row = db.one("SELECT * FROM users WHERE id=?", (user_id,))
    if not row:
        raise HTTPException(status_code=404, detail="账号不存在")
    revoked = False
    if body.role:
        if body.role not in ROLE_KEYS:
            raise HTTPException(status_code=400, detail="角色不存在")
        if row["role"] == "admin" and body.role != "admin" and _user_count_admins() <= 1:
            raise HTTPException(status_code=400, detail="至少要保留一个管理员")
        if body.role != row["role"]:
            db.execute("UPDATE users SET role=?, token_version=token_version+1 WHERE id=?",
                       (body.role, user_id))
            revoked = True
            db.oplog(kind="user", username=user["u"], ok=True,
                     message=f"账号 {row['username']} 角色改为 {ROLE_NAMES[body.role]}")
    if body.password:
        if len(body.password) < 6:
            raise HTTPException(status_code=400, detail="密码至少 6 位")
        pw, salt = db.hash_password(body.password)
        db.execute("UPDATE users SET password_hash=?, salt=?, token_version=token_version+1 WHERE id=?",
                   (pw, salt, user_id))
        revoked = True
        db.oplog(kind="user", username=user["u"], ok=True, message=f"重置账号 {row['username']} 的密码")
    return {"ok": True, "revoked": revoked}


@router.delete("/users/{user_id}")
def delete_user(user_id: int, user: dict = Depends(require_admin)):
    row = db.one("SELECT * FROM users WHERE id=?", (user_id,))
    if not row:
        raise HTTPException(status_code=404, detail="账号不存在")
    if row["username"] == user["u"]:
        raise HTTPException(status_code=400, detail="不能删除当前登录的账号")
    if row["role"] == "admin" and _user_count_admins() <= 1:
        raise HTTPException(status_code=400, detail="至少要保留一个管理员")
    db.execute("DELETE FROM users WHERE id=?", (user_id,))
    db.oplog(kind="user", username=user["u"], ok=True, message=f"删除账号 {row['username']}")
    return {"ok": True}


# ------------------------------------------------------------------ 驱动元数据
@router.get("/drivers")
def drivers():
    return {"drivers": driver_meta(), "types": TYPE_OPTIONS}


# ------------------------------------------------------------------ 设备
@router.get("/devices")
def list_devices():
    rows = [_device_out(r) for r in db.query("SELECT * FROM devices ORDER BY id")]
    snap = engine.runtime.snapshot()
    for row in rows:
        runtime = snap["devices"].get(row["id"], {})
        row["status"] = runtime.get("status") or ("disabled" if not row.get("enabled") else "offline")
        row["runtime_error"] = runtime.get("error", "")
        row["points"] = runtime.get("points", 0)
        row["latency"] = snap["stats"].get(row["id"], {}).get("latency", None)
        row["tag_count"] = len(db.query("SELECT id FROM tags WHERE device_id=?", (row["id"],)))
    return {"devices": rows}


@router.post("/devices")
def create_device(body: DeviceIn, user: dict = Depends(require_config)):
    if body.driver not in {d["key"] for d in driver_meta()}:
        raise HTTPException(status_code=400, detail="驱动类型不存在")
    device_id = db.execute(
        "INSERT INTO devices(name, driver, config, poll_interval, enabled, created_at) VALUES(?,?,?,?,?,?)",
        (body.name.strip(), body.driver, json.dumps(body.config, ensure_ascii=False),
         body.poll_interval, int(body.enabled), int(time.time())),
    )
    _refresh_runtime(device_id)
    return {"id": device_id}


@router.put("/devices/{device_id}")
def update_device(device_id: int, body: DeviceIn, user: dict = Depends(require_config)):
    if not db.one("SELECT id FROM devices WHERE id=?", (device_id,)):
        raise HTTPException(status_code=404, detail="设备不存在")
    db.execute(
        "UPDATE devices SET name=?, driver=?, config=?, poll_interval=?, enabled=? WHERE id=?",
        (body.name.strip(), body.driver, json.dumps(body.config, ensure_ascii=False),
         body.poll_interval, int(body.enabled), device_id),
    )
    _refresh_runtime(device_id)
    return {"ok": True}


@router.delete("/devices/{device_id}")
def delete_device(device_id: int, user: dict = Depends(require_config)):
    db.execute("DELETE FROM tags WHERE device_id=?", (device_id,))
    db.execute("DELETE FROM devices WHERE id=?", (device_id,))
    engine.runtime.remove_device(device_id)
    engine.runtime.reload_calc()      # 被删设备的点位若被公式引用，这里会标出来
    return {"ok": True}


@router.post("/devices/{device_id}/test")
def test_device(device_id: int, user: dict = Depends(require_config)):
    dev = db.one("SELECT * FROM devices WHERE id=?", (device_id,))
    if not dev:
        raise HTTPException(status_code=404, detail="设备不存在")
    tags = [_tag_out(t) for t in db.query("SELECT * FROM tags WHERE device_id=? ORDER BY sort, id", (device_id,))]
    driver = None
    started = time.time()
    try:
        driver = create_driver(dev["driver"], json.loads(dev["config"] or "{}"))
        driver.connect()
        sample = []
        if tags:
            values = driver.read_tags(tags[:8])
            for tag in tags[:8]:
                value = values.get(tag["id"], tag.get("_error") or "无返回")
                sample.append({"name": tag["name"], "address": tag["address"], "value": value})
        return {
            "ok": True,
            "elapsed_ms": int((time.time() - started) * 1000),
            "message": "连接成功" + ("" if tags else "（该设备还没有点位）"),
            "sample": sample,
        }
    except DriverError as exc:
        return {"ok": False, "message": str(exc), "sample": []}
    except Exception as exc:                # noqa: BLE001
        return {"ok": False, "message": f"{type(exc).__name__}: {exc}", "sample": []}
    finally:
        if driver:
            try:
                driver.close()
            except Exception:               # noqa: BLE001
                pass


@router.post("/devices/{device_id}/restart")
def restart_device(device_id: int, user: dict = Depends(require_config)):
    db.execute("UPDATE devices SET status='connecting', last_error='' WHERE id=?", (device_id,))
    _refresh_runtime(device_id)
    return {"ok": True}


# ------------------------------------------------------------------ 点位
@router.get("/tags")
def list_tags(device_id: int | None = None, kind: str = ""):
    sql = "SELECT * FROM tags"
    cond: list[str] = []
    args: list[Any] = []
    if device_id:
        cond.append("device_id=?")
        args.append(device_id)
    if kind:
        cond.append("kind=?")
        args.append(kind)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY device_id, sort, id"
    return {"tags": [_tag_out(r) for r in db.query(sql, args)]}


def _calc_payload(payload: dict) -> dict:
    """计算点位落库前清洗：公式必须能解析，地址/模拟/可写一律清空。"""
    info = calc.check(payload.get("expr"))
    if not info["ok"]:
        raise HTTPException(status_code=400, detail="公式有误：" + info["error"])
    payload["kind"] = "virtual"
    payload["address"] = ""
    payload["sim"] = ""
    payload["writable"] = False
    payload["data_type"] = "float64"
    return payload


@router.post("/tags")
def create_tag(body: TagIn, user: dict = Depends(require_config)):
    payload = body.model_dump()
    device_id = payload.pop("device_id", None)
    if payload.get("kind") == "virtual":
        payload = _calc_payload(payload)
        device_id = 0
    else:
        if not device_id or not db.one("SELECT id FROM devices WHERE id=?", (device_id,)):
            raise HTTPException(status_code=400, detail="请选择所属设备")
        payload["kind"] = "device"
        payload["expr"] = ""
        payload["address"] = _checked_address(device_id, payload["address"])
    payload["write_roles"] = _clean_roles(payload.get("write_roles"))
    cols = ", ".join(["device_id"] + TAG_COLUMNS)
    marks = ", ".join(["?"] * (len(TAG_COLUMNS) + 1))
    values = [device_id] + [int(payload[c]) if isinstance(payload[c], bool) else payload[c] for c in TAG_COLUMNS]
    tag_id = db.execute(f"INSERT INTO tags({cols}) VALUES({marks})", values)
    engine.runtime.after_tags_change(device_id or 0)
    return {"id": tag_id}


@router.put("/tags/{tag_id}")
def update_tag(tag_id: int, body: TagIn, user: dict = Depends(require_config)):
    row = db.one("SELECT * FROM tags WHERE id=?", (tag_id,))
    if not row:
        raise HTTPException(status_code=404, detail="点位不存在")
    payload = body.model_dump()
    old_device = int(row["device_id"] or 0)
    device_id = payload.pop("device_id", None) or old_device
    if payload.get("kind") == "virtual":
        payload = _calc_payload(payload)
        device_id = 0
    else:
        if not device_id or not db.one("SELECT id FROM devices WHERE id=?", (device_id,)):
            raise HTTPException(status_code=400, detail="请选择所属设备")
        payload["kind"] = "device"
        payload["expr"] = ""
        payload["address"] = _checked_address(device_id, payload["address"])
    payload["write_roles"] = _clean_roles(payload.get("write_roles"))
    sets = ", ".join(f"{c}=?" for c in ["device_id"] + TAG_COLUMNS)
    values = [device_id] + [int(payload[c]) if isinstance(payload[c], bool) else payload[c] for c in TAG_COLUMNS]
    db.execute(f"UPDATE tags SET {sets} WHERE id=?", values + [tag_id])
    engine.runtime.after_tags_change(old_device)
    if device_id != old_device:
        engine.runtime.after_tags_change(device_id)
    return {"ok": True}


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, user: dict = Depends(require_config)):
    row = db.one("SELECT device_id FROM tags WHERE id=?", (tag_id,))
    db.execute("DELETE FROM tags WHERE id=?", (tag_id,))
    if row:
        engine.runtime.after_tags_change(int(row["device_id"] or 0))
    else:
        engine.runtime.reload_calc()
    return {"ok": True}


@router.post("/tags/validate")
def validate_calc(body: ExprIn, user: dict = Depends(require_config)):
    """公式校验：语法 + 引用解析，编辑器里边写边看依赖有没有写错。"""
    info = calc.check(body.expr)
    out: dict[str, Any] = {"ok": info["ok"], "error": info["error"],
                           "refs": [], "online": info.get("online") or []}
    if not info["ok"]:
        return out
    rows = db.query(
        "SELECT t.id, t.name, COALESCE(d.name,'') AS device_name FROM tags t"
        " LEFT JOIN devices d ON d.id = t.device_id"
    )
    by_name: dict[str, list[int]] = {}
    by_device: dict[tuple[str, str], int] = {}
    for r in rows:
        if body.exclude_id and int(r["id"]) == int(body.exclude_id):
            continue
        by_name.setdefault(str(r["name"]), []).append(int(r["id"]))
        if r["device_name"]:
            by_device.setdefault((str(r["device_name"]), str(r["name"])), int(r["id"]))
    items = []
    for ref in info["refs"]:
        tid = calc.resolve_ref(ref, by_name, by_device)
        hit = db.one("SELECT name, device_id FROM tags WHERE id=?", (tid,)) if tid else None
        items.append({
            "ref": ref,
            "tag_id": tid,
            "tag_name": (hit or {}).get("name", ""),
            "device_id": (hit or {}).get("device_id", 0),
            "ok": bool(tid),
        })
    out["refs"] = items
    missing = [i["ref"] for i in items if not i["ok"]]
    if missing:
        out["ok"] = False
        out["error"] = "找不到点位：" + "、".join(missing)
    return out


# ------------------------------------------------------------------ 点位批量导入导出
@router.get("/tags/export.csv")
def export_tags(device_id: int | None = None, kind: str = "", user: dict = Depends(require_config)):
    sql = "SELECT * FROM tags"
    cond: list[str] = []
    args: list[Any] = []
    if device_id:
        cond.append("device_id=?")
        args.append(device_id)
    if kind:
        cond.append("kind=?")
        args.append(kind)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY device_id, sort, id"
    rows = db.query(sql, args)
    devices = {int(d["id"]): str(d["name"]) for d in db.query("SELECT id,name FROM devices")}
    data = tagio.export_csv(rows, devices).encode("utf-8")
    fname = f"ne-view-tags-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.post("/tags/import")
def import_tags(body: CsvIn, user: dict = Depends(require_config)):
    """CSV 批量导入：先 dry_run 看预览，确认后再落库。"""
    try:
        result = tagio.apply_csv(
            body.csv, body.device_id, mode=(body.mode or "append"),
            normalize_address=_checked_address, dry_run=bool(body.dry_run),
        )
    except Exception as exc:            # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"导入失败：{exc}") from None
    if not body.dry_run:
        for did in result.get("device_ids") or []:
            engine.runtime.after_tags_change(int(did))
        engine.runtime.reload_calc()
    return result


# ------------------------------------------------------------------ 点位 / 设备模板
def _template_payload(tid: str) -> dict | None:
    if str(tid).isdigit():
        row = db.one("SELECT * FROM tag_templates WHERE id=?", (int(tid),))
        if not row:
            return None
        try:
            payload = json.loads(row.get("payload") or "{}")
        except json.JSONDecodeError:
            payload = {}
        return {"name": row["name"], "kind": row.get("kind") or "tags", "payload": payload}
    for item in tagio.BUILTIN_TEMPLATES:
        if item["id"] == str(tid):
            return {"name": item["name"], "kind": "tags", "payload": item["payload"]}
    return None


@router.get("/tag-templates")
def list_tag_templates(user: dict = Depends(require_config)):
    return {"templates": tagio.list_templates()}


@router.post("/tag-templates")
def create_tag_template(body: TagTemplateIn, user: dict = Depends(require_config)):
    try:
        tid = tagio.save_template(body.name, body.kind, body.device_id, body.note, body.tag_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"id": tid}


@router.delete("/tag-templates/{tid}")
def remove_tag_template(tid: str, user: dict = Depends(require_config)):
    if not str(tid).isdigit():
        raise HTTPException(status_code=400, detail="内置模板不能删除")
    tagio.delete_template(int(tid))
    return {"ok": True}


@router.post("/tag-templates/{tid}/apply")
def apply_tag_template(tid: str, body: TagTemplateApplyIn, user: dict = Depends(require_config)):
    item = _template_payload(tid)
    if not item:
        raise HTTPException(status_code=404, detail="模板不存在")
    payload = item["payload"] or {}
    device_id = body.device_id
    created_device = None
    if body.new_device_name.strip():
        driver = payload.get("driver") or ""
        if driver not in {d["key"] for d in driver_meta()}:
            raise HTTPException(status_code=400, detail="这个模板没有可用的驱动配置，请选一台已有设备导入")
        device_id = db.execute(
            "INSERT INTO devices(name, driver, config, poll_interval, enabled, created_at) VALUES(?,?,?,?,1,?)",
            (body.new_device_name.strip(), driver,
             json.dumps(payload.get("config") or {}, ensure_ascii=False),
             float(payload.get("poll_interval") or 1.0), int(time.time())),
        )
        created_device = device_id
        _refresh_runtime(device_id)
    if not device_id:
        raise HTTPException(status_code=400, detail="请选择要导入到哪台设备，或填写新设备名称")
    try:
        res = tagio.apply_template(payload, int(device_id), body.name_prefix, body.address_from,
                                   body.address_to, normalize_address=_checked_address)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    engine.runtime.after_tags_change(int(device_id))
    db.oplog(kind="config", username=user.get("u") or "", device_name=body.new_device_name or "",
             message=f"套用模板「{item['name']}」，新建 {res['created']} 个点位", ip="")
    return {"ok": True, "device_id": device_id, "created_device": created_device, **res}


@router.post("/tags/batch")
def batch_tags(body: BatchTagsIn, user: dict = Depends(require_config)):
    if not db.one("SELECT id FROM devices WHERE id=?", (body.device_id,)):
        raise HTTPException(status_code=400, detail="设备不存在")
    created, errors = 0, []
    sort = db.one("SELECT COALESCE(MAX(sort),0) AS m FROM tags WHERE device_id=?", (body.device_id,))["m"]
    for line_no, line in enumerate(body.text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.replace("\t", ",").split(",")]
        if len(parts) < 2:
            errors.append(f"第 {line_no} 行：至少需要「名称, 地址」")
            continue
        name, address = parts[0], parts[1]
        try:
            address = _checked_address(body.device_id, address)
        except HTTPException as exc:
            errors.append(f"第 {line_no} 行：{exc.detail}")
            continue
        data_type = parts[2] if len(parts) > 2 and parts[2] else "auto"
        unit = parts[3] if len(parts) > 3 else ""
        try:
            decimals = int(float(parts[4])) if len(parts) > 4 and parts[4] else 2
        except ValueError:
            decimals = 2
        sort += 1
        db.execute(
            "INSERT INTO tags(device_id,name,address,data_type,unit,decimals,sort,alarm_enabled)"
            " VALUES(?,?,?,?,?,?,?,1)",
            (body.device_id, name, address, data_type, unit, decimals, sort),
        )
        created += 1
    engine.runtime.after_tags_change(body.device_id)
    return {"created": created, "errors": errors}


def _val_txt(row: dict | None, value) -> str:
    """审计里记录人类可读的写入值（BOOL 统一成 1/0）。"""
    txt = str(value)
    dt = ((row or {}).get("data_type") or "").lower()
    if dt == "bool":
        return "1" if txt.strip().lower() in ("1", "true", "on", "yes", "是", "开") else "0"
    return txt


def _clean_roles(raw: str | None) -> str:
    """点位级写值角色白名单，存成 "admin,engineer"；空串表示所有登录角色都能写。"""
    keys = [p.strip() for p in str(raw or "").replace("，", ",").split(",") if p.strip()]
    out: list[str] = []
    for k in keys:
        if k in ROLE_KEYS and k not in out:
            out.append(k)
    return ",".join(out)


def _role_can_write(row: dict, user: dict) -> bool:
    """admin 始终可写；其余角色看点位白名单，白名单为空表示不限制。"""
    role = (user or {}).get("r") or "operator"
    if role == "admin":
        return True
    allow = [p for p in str((row or {}).get("write_roles") or "").split(",") if p]
    return not allow or role in allow


def _device_status(device_id: int) -> str:
    st = engine.runtime.snapshot().get("devices", {}).get(device_id) or {}
    return str(st.get("status") or "offline")


_OFFLINE_NAMES = {"offline": "离线", "error": "通讯异常", "disabled": "已停用", "connecting": "正在连接"}


def _write_block_reason(row: dict, user: dict) -> tuple[int, str]:
    """返回 (HTTP 状态码, 原因)，0 表示允许写。"""
    if not row.get("writable"):
        return 400, "该点位未开启写入权限"
    if not _role_can_write(row, user):
        allow = "、".join(ROLE_NAMES.get(k, k) for k in str(row.get("write_roles") or "").split(",") if k)
        return 403, f"当前账号（{ROLE_NAMES.get(user.get('r') or 'operator')}）没有该点位的写权限，可写角色：{allow or '管理员'}"
    status = _device_status(row["device_id"])
    if status in _OFFLINE_NAMES:
        return 409, f"设备{_OFFLINE_NAMES[status]}，无法写值（点动与按钮已阻止，避免误操作）"
    return 0, ""


def _write_once(row: dict, value: Any, user: dict, ip: str, note: str = "") -> tuple[bool, str, Any]:
    """真正下发一次并落审计，返回 (是否成功, 消息, 回读值)。"""
    tag_id = row["id"]
    dev = db.one("SELECT name FROM devices WHERE id=?", (row["device_id"],)) or {}
    vtxt = _val_txt(row, value)
    base = dict(kind="write", username=user.get("u", ""), tag_id=tag_id, tag_name=row["name"],
                device_name=dev.get("name", ""), value=vtxt, ip=ip)
    try:
        back = engine.write_tag_value(_tag_out(row), value)
    except (DriverError, TagError) as exc:
        db.oplog(ok=False, message=(note + str(exc)).strip(), **base)
        return False, str(exc), None
    except Exception as exc:                # noqa: BLE001
        msg = f"写入失败：{type(exc).__name__}: {exc}"
        db.oplog(ok=False, message=(note + msg).strip(), **base)
        return False, msg, None
    msg = "下发成功" if back is None else f"下发成功，回读 {_val_txt(row, back)}"
    db.oplog(ok=True, message=(note + msg).strip(), **base)
    return True, msg, back


_PULSE_TIMERS: dict[int, threading.Timer] = {}
_PULSE_LOCK = threading.Lock()


def _cancel_pulse(tag_id: int) -> None:
    with _PULSE_LOCK:
        timer = _PULSE_TIMERS.pop(tag_id, None)
    if timer:
        timer.cancel()


@router.post("/tags/{tag_id}/write")
def write_tag(tag_id: int, body: WriteIn, request: Request, user: dict = Depends(current_user)):
    row = db.one("SELECT * FROM tags WHERE id=?", (tag_id,))
    ip = _client_ip(request)
    vtxt = _val_txt(row, body.value)
    if not row:
        db.oplog(kind="write", username=user.get("u", ""), tag_id=tag_id, value=vtxt,
                 ok=False, message="点位不存在", ip=ip)
        raise HTTPException(status_code=404, detail="点位不存在")
    code, reason = _write_block_reason(row, user)
    if code:
        db.oplog(kind="write", username=user.get("u", ""), tag_id=tag_id, tag_name=row["name"],
                 value=vtxt, ok=False, message=reason, ip=ip)
        raise HTTPException(status_code=code, detail=reason)
    _cancel_pulse(tag_id)                   # 手动写值覆盖未完成的点动，避免被定时复位
    events.cancel_hold(tag_id)
    ok, msg, back = _write_once(row, body.value, user, ip)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "readback": back}


@router.post("/tags/{tag_id}/pulse")
def pulse_tag(tag_id: int, body: PulseIn, request: Request, user: dict = Depends(current_user)):
    """点动写值：立刻写 value，ms 后自动写 0。值只允许布尔/数字，ms 限 100–10000。"""
    row = db.one("SELECT * FROM tags WHERE id=?", (tag_id,))
    ip = _client_ip(request)
    if not row:
        db.oplog(kind="write", username=user.get("u", ""), tag_id=tag_id, value=str(body.value),
                 ok=False, message="点位不存在", ip=ip)
        raise HTTPException(status_code=404, detail="点位不存在")
    code, reason = _write_block_reason(row, user)
    if code:
        db.oplog(kind="write", username=user.get("u", ""), tag_id=tag_id, tag_name=row["name"],
                 value=str(body.value), ok=False, message=reason, ip=ip)
        raise HTTPException(status_code=code, detail=reason)
    ms = max(100, min(int(body.ms or 800), 10000))
    _cancel_pulse(tag_id)
    events.cancel_hold(tag_id)
    ok, msg, back = _write_once(row, body.value, user, ip, note=f"点动（{ms}ms 后自动复位）：")
    if not ok:
        raise HTTPException(status_code=400, detail=msg)

    def _reset() -> None:
        try:
            fresh = db.one("SELECT * FROM tags WHERE id=?", (tag_id,))
            if fresh:
                _write_once(fresh, 0, user, ip, note="点动自动复位：")
        finally:
            with _PULSE_LOCK:
                _PULSE_TIMERS.pop(tag_id, None)

    timer = threading.Timer(ms / 1000.0, _reset)
    timer.daemon = True
    with _PULSE_LOCK:
        _PULSE_TIMERS[tag_id] = timer
    timer.start()
    return {"ok": True, "ms": ms, "readback": back}


# ------------------------------------------------------------------ 按住（jog）与 deadman
class HoldIn(BaseModel):
    value: Any = 1
    max_ms: int = 0


class EventIn(BaseModel):
    widget_id: int
    event: str = "onClick"
    dry_run: bool = False


@router.post("/tags/{tag_id}/hold")
def hold_tag(tag_id: int, body: HoldIn, request: Request, user: dict = Depends(current_user)):
    """按住写值：立刻写 value 并登记会话，前端每秒心跳续期；断网/超时由后台自动写 0。"""
    row = db.one("SELECT * FROM tags WHERE id=?", (tag_id,))
    if not row:
        raise HTTPException(status_code=404, detail="点位不存在")
    try:
        return events.hold_begin(row, body.value, user, _client_ip(request), int(body.max_ms or 0))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tags/{tag_id}/hold/heartbeat")
def hold_heartbeat(tag_id: int, user: dict = Depends(current_user)):
    try:
        return events.hold_heartbeat(tag_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/tags/{tag_id}/hold/release")
def hold_release(tag_id: int, user: dict = Depends(current_user)):
    try:
        return events.hold_release(tag_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/holds")
def list_holds(user: dict = Depends(require_config)):
    return {"holds": events.active_holds()}


@router.post("/screen/{screen_id}/event")
def run_widget_event(screen_id: int, body: EventIn, request: Request,
                     user: dict | None = Depends(optional_user)):
    """组件事件入口：前端只报 widget_id + event，写值由服务端按动作链执行并审计。"""
    widget = db.one("SELECT * FROM widgets WHERE id=?", (body.widget_id,))
    if not widget:
        raise HTTPException(status_code=404, detail="组件不存在")
    if int(widget["screen_id"]) != int(screen_id):
        raise HTTPException(status_code=400, detail="组件不属于该屏幕")
    event = str(body.event or "onClick")
    if event not in ("onClick", "onPress", "onRelease"):
        raise HTTPException(status_code=400, detail="不支持的事件类型")
    ip = _client_ip(request)
    who = (user or {}).get("u") or ip or "anonymous"
    if not body.dry_run and events._guard_hit((who, body.widget_id, event)):
        return {"ok": False, "throttled": True, "steps": [], "results": [],
                "error": "操作过于频繁，请稍后再试"}
    out = events.run_chain(widget, event, user, ip, dry_run=bool(body.dry_run))
    if body.dry_run:
        out["describe"] = events.describe_actions(
            events.normalize_actions(events._widget_events(widget).get(event)))
    return out


# ------------------------------------------------------------------ 大屏与组件
def _screen_payload(screen_id: int) -> dict:
    row = db.one("SELECT * FROM screens WHERE id=?", (screen_id,))
    if not row:
        row = {"id": 1, "name": "主屏", "title": "", "subtitle": "", "options": "{}",
               "allowed_roles": ""}
    out = dict(row)
    try:
        out["options"] = json.loads(row.get("options") or "{}")
    except json.JSONDecodeError:
        out["options"] = {}
    out["allowed_roles"] = str(row.get("allowed_roles") or "")
    out["widgets"] = [_widget_out(w) for w in
                      db.query("SELECT * FROM widgets WHERE screen_id=? ORDER BY sort, id", (screen_id,))]
    return out


def _screen_row(screen_id: int) -> dict | None:
    return db.one("SELECT * FROM screens WHERE id=?", (screen_id,))


@router.get("/screen")
def get_screen(screen_id: int = 1, user: dict | None = Depends(optional_user)):
    row = _screen_row(screen_id)
    if row and not _can_manage_screens(user) and not _screen_visible(row, user):
        raise HTTPException(status_code=403, detail="当前账号没有这块屏幕的查看权限")
    return _screen_payload(screen_id)


@router.put("/screen/{screen_id}")
def update_screen(screen_id: int, body: ScreenIn, user: dict = Depends(require_config)):
    if body.allowed_roles is None:
        db.execute(
            "INSERT INTO screens(id,name,title,subtitle,options,sort) VALUES(?,?,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET name=excluded.name, title=excluded.title,"
            " subtitle=excluded.subtitle, options=excluded.options, sort=excluded.sort",
            (screen_id, body.name, body.title, body.subtitle,
             json.dumps(body.options, ensure_ascii=False), body.sort),
        )
    else:
        db.execute(
            "INSERT INTO screens(id,name,title,subtitle,options,sort,allowed_roles)"
            " VALUES(?,?,?,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET name=excluded.name, title=excluded.title,"
            " subtitle=excluded.subtitle, options=excluded.options, sort=excluded.sort,"
            " allowed_roles=excluded.allowed_roles",
            (screen_id, body.name, body.title, body.subtitle,
             json.dumps(body.options, ensure_ascii=False), body.sort,
             _clean_roles(body.allowed_roles)),
        )
    return {"ok": True}


# ------------------------------------------------------------------ 多屏管理
def _screens_payload(user: dict | None) -> list[dict]:
    rows = db.query("SELECT * FROM screens ORDER BY sort, id")
    counts = {r["screen_id"]: r["c"] for r in
              db.query("SELECT screen_id, COUNT(*) AS c FROM widgets GROUP BY screen_id")}
    out = []
    for row in rows:
        if not _can_manage_screens(user) and not _screen_visible(row, user):
            continue
        item = dict(row)
        try:
            item["options"] = json.loads(row.get("options") or "{}")
        except json.JSONDecodeError:
            item["options"] = {}
        item["allowed_roles"] = str(row.get("allowed_roles") or "")
        item["widget_count"] = counts.get(row["id"], 0)
        item["sort"] = int(row.get("sort") or 0)
        out.append(item)
    return out


@router.get("/screens")
def list_screens(user: dict | None = Depends(optional_user)):
    return {"screens": _screens_payload(user)}


@router.post("/screens")
def create_screen(body: ScreenIn, user: dict = Depends(require_config)):
    max_id = (db.one("SELECT COALESCE(MAX(id),0) AS m FROM screens") or {}).get("m", 0)
    max_sort = (db.one("SELECT COALESCE(MAX(sort),0) AS m FROM screens") or {}).get("m", 0)
    sid = int(max_id) + 1
    db.execute(
        "INSERT INTO screens(id,name,title,subtitle,options,sort,allowed_roles)"
        " VALUES(?,?,?,?,?,?,?)",
        (sid, body.name or f"第 {sid} 屏", body.title, body.subtitle,
         json.dumps(body.options or {"cols": 12, "rows": 8}, ensure_ascii=False),
         int(max_sort) + 1, _clean_roles(body.allowed_roles or "")),
    )
    _bump_layout()
    return {"id": sid}


@router.delete("/screens/{screen_id}")
def delete_screen(screen_id: int, user: dict = Depends(require_config)):
    total = (db.one("SELECT COUNT(*) AS c FROM screens") or {}).get("c", 0)
    if int(total) <= 1:
        raise HTTPException(status_code=400, detail="至少要保留一个屏幕")
    db.execute("DELETE FROM widgets WHERE screen_id=?", (screen_id,))
    db.execute("DELETE FROM screens WHERE id=?", (screen_id,))
    _bump_layout()
    return {"ok": True}


@router.post("/screens/{screen_id}/duplicate")
def duplicate_screen(screen_id: int, user: dict = Depends(require_config)):
    src = db.one("SELECT * FROM screens WHERE id=?", (screen_id,))
    if not src:
        raise HTTPException(status_code=404, detail="屏幕不存在")
    max_id = (db.one("SELECT COALESCE(MAX(id),0) AS m FROM screens") or {}).get("m", 0)
    max_sort = (db.one("SELECT COALESCE(MAX(sort),0) AS m FROM screens") or {}).get("m", 0)
    sid = int(max_id) + 1
    db.execute(
        "INSERT INTO screens(id,name,title,subtitle,options,sort,allowed_roles)"
        " VALUES(?,?,?,?,?,?,?)",
        (sid, f"{src['name']} 副本", src["title"], src["subtitle"], src.get("options") or "{}",
         int(max_sort) + 1, src.get("allowed_roles") or ""),
    )
    for w in db.query("SELECT * FROM widgets WHERE screen_id=? ORDER BY sort, id", (screen_id,)):
        db.execute(
            "INSERT INTO widgets(screen_id,type,title,subtitle,tags,options,x,y,w,h,"
            "px_x,px_y,px_w,px_h,z,locked,hidden,group_id,sort)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, w["type"], w["title"], w["subtitle"], w["tags"], w["options"], w["x"], w["y"],
             w["w"], w["h"], w.get("px_x") or 0, w.get("px_y") or 0, w.get("px_w") or 0,
             w.get("px_h") or 0, w.get("z") or 0, w.get("locked") or 0, w.get("hidden") or 0,
             w.get("group_id") or "", w.get("sort") or 0),
        )
    _bump_layout()
    return {"id": sid}


@router.post("/widgets")
def create_widget(body: WidgetIn, user: dict = Depends(require_config)):
    px = (body.px_x, body.px_y, body.px_w, body.px_h)
    if px[2] is None or px[3] is None or int(px[2]) <= 0 or int(px[3]) <= 0:
        px = db.px_from_grid(body.x, body.y, max(1, body.w), max(1, body.h))
    wid = db.execute(
        "INSERT INTO widgets(screen_id,type,title,subtitle,tags,options,x,y,w,h,"
        "px_x,px_y,px_w,px_h,z,locked,hidden,group_id,sort)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.screen_id, body.type, body.title, body.subtitle, json.dumps(body.tags),
         json.dumps(body.options, ensure_ascii=False), body.x, body.y, body.w, body.h,
         int(px[0] or 0), int(px[1] or 0), int(px[2]), int(px[3]), body.z,
         int(body.locked), int(body.hidden), body.group_id or "", body.sort),
    )
    return {"id": wid}


@router.put("/widgets/{widget_id}")
def update_widget(widget_id: int, body: WidgetIn, user: dict = Depends(require_config)):
    row = db.one("SELECT * FROM widgets WHERE id=?", (widget_id,))
    if not row:
        raise HTTPException(status_code=404, detail="组件不存在")
    px_x = int(body.px_x if body.px_x is not None else (row.get("px_x") or 0))
    px_y = int(body.px_y if body.px_y is not None else (row.get("px_y") or 0))
    px_w = int(body.px_w if body.px_w is not None else (row.get("px_w") or 240))
    px_h = int(body.px_h if body.px_h is not None else (row.get("px_h") or 130))
    db.execute(
        "UPDATE widgets SET screen_id=?, type=?, title=?, subtitle=?, tags=?, options=?,"
        " x=?, y=?, w=?, h=?, px_x=?, px_y=?, px_w=?, px_h=?, z=?,"
        " locked=?, hidden=?, group_id=?, sort=? WHERE id=?",
        (body.screen_id, body.type, body.title, body.subtitle, json.dumps(body.tags),
         json.dumps(body.options, ensure_ascii=False), body.x, body.y, body.w, body.h,
         px_x, px_y, px_w, px_h, body.z, int(body.locked), int(body.hidden),
         body.group_id or "", body.sort, widget_id),
    )
    return {"ok": True}


@router.delete("/widgets/{widget_id}")
def delete_widget(widget_id: int, user: dict = Depends(require_config)):
    db.execute("DELETE FROM widgets WHERE id=?", (widget_id,))
    return {"ok": True}


@router.post("/widgets/layout")
def save_layout(body: LayoutIn, user: dict = Depends(require_config)):
    for item in body.items:
        if "id" not in item:
            continue
        row = db.one("SELECT * FROM widgets WHERE id=?", (int(item["id"]),))
        if not row:
            continue
        px_x = int(item.get("px_x", row.get("px_x") or 0))
        px_y = int(item.get("px_y", row.get("px_y") or 0))
        px_w = max(60, int(item.get("px_w", row.get("px_w") or 240)))
        px_h = max(48, int(item.get("px_h", row.get("px_h") or 130)))
        z = int(item.get("z", row.get("z") or 0))
        db.execute(
            "UPDATE widgets SET px_x=?, px_y=?, px_w=?, px_h=?, z=?, screen_id=?, sort=? WHERE id=?",
            (px_x, px_y, px_w, px_h, z, int(item.get("screen_id", row["screen_id"])),
             int(item.get("sort", row.get("sort") or 0)), int(item["id"])),
        )
    return {"ok": True}


@router.post("/layout/publish")
def publish_layout(user: dict = Depends(require_config)):
    """编辑器整屏保存完成后只发布一次，避免大屏在逐组件保存时反复刷新。"""
    return {"ok": True, "layout_version": _bump_layout()}


# ------------------------------------------------------------------ 运行数据
@router.get("/monitor/bootstrap")
def bootstrap(screen_id: int = 1, user: dict | None = Depends(optional_user)):
    screens = _screens_payload(user)
    visible_ids = [int(s["id"]) for s in screens]
    if visible_ids and int(screen_id) not in visible_ids:
        # 无权访问请求的屏时退回第一块可见屏，大屏不会白屏
        screen_id = visible_ids[0]
    devices = [_device_out(r) for r in db.query("SELECT * FROM devices ORDER BY id")]
    tags = [_tag_out(r) for r in db.query("SELECT * FROM tags ORDER BY device_id, sort, id")]
    screen = _screen_payload(screen_id)
    settings = {r["key"]: r["value"] for r in db.query("SELECT * FROM settings")}
    snap = engine.runtime.snapshot()
    return {
        "screen": screen,
        "screens": screens,
        "devices": devices,
        "tags": tags,
        "settings": settings,
        "layout_version": int(settings.get("layout_version") or 0),
        "values": snap["values"],
        "device_state": snap["devices"],
        "alarms": sorted(snap["alarms"].values(),
                         key=lambda a: (a.get("priority") or 2, -(a.get("ts") or 0))),
        "user": {"u": (user or {}).get("u") or "", "r": role_of(user)} if user else None,
    }


@router.get("/monitor/realtime")
def realtime():
    return engine.runtime.snapshot()


@router.get("/history/compare")
def history_compare(tag_ids: str, hours: float = 1, points: int = 600):
    """多点位趋势对比：一条曲线一个点位，返回同一时间窗内的数据。"""
    ids = []
    for part in str(tag_ids or "").replace(" ", "").split(","):
        if part.isdigit() and int(part) not in ids:
            ids.append(int(part))
    ids = ids[:6]
    end = int(time.time())
    start = end - max(1, int(hours * 3600))
    points = max(60, min(int(points or 600), 2000))
    series = []
    for tid in ids:
        row = db.one("SELECT t.name, t.unit, d.name AS device_name FROM tags t "
                     "LEFT JOIN devices d ON d.id=t.device_id WHERE t.id=?", (tid,))
        if not row:
            continue
        rows = db.query(
            "SELECT ts, value FROM history WHERE tag_id=? AND ts>=? AND ts<=? ORDER BY ts",
            (tid, start, end),
        )
        if len(rows) > points:
            step = len(rows) / points
            rows = [rows[int(i * step)] for i in range(points)]
        vals = [r["value"] for r in rows if r["value"] is not None]
        series.append({
            "tag_id": tid,
            "name": row["name"],
            "device_name": row.get("device_name") or "",
            "unit": row.get("unit") or "",
            "points": [[r["ts"] * 1000, r["value"]] for r in rows],
            "stats": {
                "min": min(vals) if vals else None,
                "max": max(vals) if vals else None,
                "avg": round(sum(vals) / len(vals), 3) if vals else None,
                "count": len(rows),
            },
        })
    return {"series": series, "from": start * 1000, "to": end * 1000, "hours": hours}


@router.get("/history/export.csv")
def export_history_csv(tag_ids: str, hours: float = 1):
    """趋势数据导出为宽表 CSV：时间 + 每个点位一列（Excel 直接画图）。"""
    ids = []
    for part in str(tag_ids or "").replace(" ", "").split(","):
        if part.isdigit() and int(part) not in ids:
            ids.append(int(part))
    ids = ids[:6]
    end = int(time.time())
    start = end - max(1, int(hours * 3600))
    heads, series = [], []
    for tid in ids:
        row = db.one("SELECT name, unit FROM tags WHERE id=?", (tid,))
        if not row:
            continue
        unit = (row.get("unit") or "").strip()
        heads.append(f"{row['name']}({unit})" if unit else row["name"])
        rows = db.query(
            "SELECT ts, value FROM history WHERE tag_id=? AND ts>=? AND ts<=? ORDER BY ts",
            (tid, start, end),
        )
        series.append({r["ts"]: r["value"] for r in rows})
    stamps = sorted(set().union(*[set(s.keys()) for s in series])) if series else []
    if len(stamps) > 50000:                 # 防爆表：超量均匀抽样
        step = len(stamps) / 50000
        stamps = [stamps[int(i * step)] for i in range(50000)]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["时间"] + heads)
    for ts in stamps:
        writer.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))]
                        + ["" if s.get(ts) is None else s.get(ts) for s in series])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    fname = f"history-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/history")
def history(tag_id: int, hours: float = 1, points: int = 600):
    end = int(time.time())
    start = end - int(hours * 3600)
    rows = db.query(
        "SELECT ts, value FROM history WHERE tag_id=? AND ts>=? AND ts<=? ORDER BY ts",
        (tag_id, start, end),
    )
    if len(rows) > points:
        step = len(rows) / points
        rows = [rows[int(i * step)] for i in range(points)]
    values = [r["value"] for r in rows if r["value"] is not None]
    return {
        "points": [[r["ts"] * 1000, r["value"]] for r in rows],
        "stats": {
            "min": min(values) if values else None,
            "max": max(values) if values else None,
            "avg": round(sum(values) / len(values), 3) if values else None,
            "count": len(rows),
        },
    }


@router.get("/alarms")
def alarms(active_only: bool = True, limit: int = 200):
    if active_only:
        rows = db.query(
            "SELECT a.*, t.name AS tag_name, t.unit AS unit, d.name AS device_name"
            " FROM alarms a LEFT JOIN tags t ON t.id=a.tag_id LEFT JOIN devices d ON d.id=a.device_id"
            " WHERE a.cleared_at IS NULL"
            " ORDER BY COALESCE(a.priority,2), a.ts DESC LIMIT ?", (limit,))
    else:
        rows = db.query(
            "SELECT a.*, t.name AS tag_name, t.unit AS unit, d.name AS device_name"
            " FROM alarms a LEFT JOIN tags t ON t.id=a.tag_id LEFT JOIN devices d ON d.id=a.device_id"
            " ORDER BY a.ts DESC LIMIT ?", (limit,))
    now = int(time.time())
    for r in rows:
        r["shelved"] = bool(r.get("shelved_until") and r["shelved_until"] > now)
    return {"alarms": rows}


class ShelveIn(BaseModel):
    minutes: int = 15
    reason: str = ""


@router.post("/alarms/{alarm_id}/ack")
def ack_alarm(alarm_id: int, user: dict = Depends(current_user)):
    now = int(time.time())
    row = db.one("SELECT * FROM alarms WHERE id=?", (alarm_id,))
    if not row:
        raise HTTPException(status_code=404, detail="报警不存在")
    db.execute("UPDATE alarms SET ack=1, ack_at=?, ack_by=? WHERE id=?",
               (now, user.get("u", ""), alarm_id))
    engine.runtime.patch_alarm(alarm_id, ack=1, ack_at=now, ack_by=user.get("u", ""))
    db.oplog(kind="alarm", username=user.get("u", ""), tag_id=row.get("tag_id"),
             tag_name=row.get("tag_name") or "", value="", ok=True,
             message=f"确认报警：{row.get('message') or ''}")
    return {"ok": True, "ack_at": now, "ack_by": user.get("u", "")}


@router.post("/alarms/ack-all")
def ack_all(user: dict = Depends(current_user)):
    now = int(time.time())
    rows = db.query("SELECT id FROM alarms WHERE cleared_at IS NULL AND ack=0")
    db.execute("UPDATE alarms SET ack=1, ack_at=?, ack_by=? WHERE cleared_at IS NULL",
               (now, user.get("u", "")))
    for r in rows:
        engine.runtime.patch_alarm(r["id"], ack=1, ack_at=now, ack_by=user.get("u", ""))
    db.oplog(kind="alarm", username=user.get("u", ""), ok=True,
             message=f"一键确认 {len(rows)} 条活动报警")
    return {"ok": True, "count": len(rows)}


@router.post("/alarms/{alarm_id}/shelve")
def shelve_alarm(alarm_id: int, body: ShelveIn, user: dict = Depends(current_user)):
    """搁置：N 分钟内不再响铃/播报，但记录保留、原因必填，到点自动恢复。"""
    row = db.one("SELECT * FROM alarms WHERE id=?", (alarm_id,))
    if not row:
        raise HTTPException(status_code=404, detail="报警不存在")
    minutes = max(1, min(int(body.minutes or 15), 240))
    reason = (body.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="搁置必须填写原因，便于事后追溯")
    until = int(time.time()) + minutes * 60
    db.execute("UPDATE alarms SET shelved_until=?, shelve_by=?, shelve_reason=?, ack=1, ack_at=?, ack_by=?"
               " WHERE id=?", (until, user.get("u", ""), reason, int(time.time()), user.get("u", ""), alarm_id))
    engine.runtime.patch_alarm(alarm_id, shelved_until=until, shelve_by=user.get("u", ""),
                               shelve_reason=reason, ack=1)
    db.oplog(kind="alarm", username=user.get("u", ""), tag_id=row.get("tag_id"),
             ok=True, message=f"搁置报警 {minutes} 分钟：{reason}")
    return {"ok": True, "shelved_until": until}


@router.post("/alarms/{alarm_id}/unshelve")
def unshelve_alarm(alarm_id: int, user: dict = Depends(current_user)):
    db.execute("UPDATE alarms SET shelved_until=0 WHERE id=?", (alarm_id,))
    engine.runtime.patch_alarm(alarm_id, shelved_until=0)
    db.oplog(kind="alarm", username=user.get("u", ""), ok=True, message=f"取消搁置 报警#{alarm_id}")
    return {"ok": True}


# ------------------------------------------------------------------ 操作审计
def _oplog_filter(kind: str, username: str, q: str, start: int, end: int, ok: str):
    where, args = ["1=1"], []
    if kind:
        where.append("kind=?")
        args.append(kind)
    if username:
        where.append("username=?")
        args.append(username)
    if q:
        where.append("(tag_name LIKE ? OR device_name LIKE ? OR message LIKE ? OR value LIKE ?)")
        args.extend([f"%{q}%"] * 4)
    if start:
        where.append("ts>=?")
        args.append(int(start))
    if end:
        where.append("ts<=?")
        args.append(int(end))
    if ok in ("1", "0"):
        where.append("ok=?")
        args.append(int(ok))
    return " AND ".join(where), args


@router.get("/oplogs")
def list_oplogs(limit: int = 50, offset: int = 0, kind: str = "", username: str = "",
                q: str = "", start: int = 0, end: int = 0, ok: str = "",
                user: dict = Depends(require_config)):
    cond, args = _oplog_filter(kind, username, q, start, end, ok)
    total = int((db.one(f"SELECT COUNT(*) AS c FROM oplogs WHERE {cond}", args) or {}).get("c", 0))
    rows = db.query(
        f"SELECT * FROM oplogs WHERE {cond} ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
        args + [max(1, min(int(limit), 500)), max(0, int(offset))],
    )
    users = [r["username"] for r in
             db.query("SELECT DISTINCT username FROM oplogs WHERE username<>'' ORDER BY username")]
    stats = db.one("""SELECT COUNT(*) AS total_all,
        SUM(CASE WHEN kind='write' THEN 1 ELSE 0 END) AS writes,
        SUM(CASE WHEN kind='write' AND ok=1 THEN 1 ELSE 0 END) AS write_ok,
        SUM(CASE WHEN kind='write' AND ok=0 THEN 1 ELSE 0 END) AS write_fail,
        SUM(CASE WHEN kind='login' THEN 1 ELSE 0 END) AS logins,
        SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS fails
        FROM oplogs""") or {}
    stats = {k: int(v or 0) for k, v in stats.items()}
    return {"total": total, "rows": rows, "users": users, "stats": stats}


@router.get("/oplogs/export.csv")
def export_oplogs(kind: str = "", username: str = "", q: str = "", start: int = 0,
                  end: int = 0, ok: str = "", user: dict = Depends(require_config)):
    cond, args = _oplog_filter(kind, username, q, start, end, ok)
    rows = db.query(f"SELECT * FROM oplogs WHERE {cond} ORDER BY ts DESC, id DESC LIMIT 20000", args)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["时间", "类型", "用户", "点位", "设备", "写入值", "结果", "说明", "来源IP"])
    kind_cn = {"write": "写值", "login": "登录", "config": "配置", "alarm": "报警",
               "user": "账号", "hold": "点动", "script": "脚本"}
    for r in rows:
        writer.writerow([
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"] or 0)),
            kind_cn.get(r["kind"], r["kind"] or ""), r["username"] or "", r["tag_name"] or "",
            r["device_name"] or "", r["value"] or "", "成功" if r["ok"] else "失败",
            r["message"] or "", r["ip"] or "",
        ])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    fname = f"oplogs-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ------------------------------------------------------------------ 报警推送
class NotifyIn(BaseModel):
    config: dict[str, Any] = {}


class NotifyTestIn(BaseModel):
    channel: str = "wecom"


@router.get("/notify/config")
def get_notify_config(user: dict = Depends(require_config)):
    return {"config": notify.mask_config(notify.load_config())}


@router.put("/notify/config")
def put_notify_config(body: NotifyIn, user: dict = Depends(require_config)):
    cur = notify.load_config()
    merged = notify.apply_secret(cur, body.config)
    cfg = notify.save_config(merged)
    db.oplog(kind="config", username=user.get("u", ""), ok=True,
             message="修改报警推送配置")
    return {"config": notify.mask_config(cfg)}


@router.post("/notify/test")
def test_notify(body: NotifyTestIn, user: dict = Depends(require_config)):
    channel = body.channel if body.channel in ("wecom", "dingtalk", "mail") else ""
    if not channel:
        raise HTTPException(status_code=400, detail="渠道只能是 wecom / dingtalk / mail")
    ok, msg = notify.test_channel(channel)
    notify.log(channel, ok, "测试消息", msg)
    return {"ok": ok, "message": msg, "channel_cn": notify.CHANNEL_CN.get(channel, channel)}


@router.get("/notify/log")
def notify_log(limit: int = 30, user: dict = Depends(require_config)):
    rows = db.query("SELECT * FROM notify_log ORDER BY id DESC LIMIT ?",
                    (max(1, min(int(limit or 30), 200)),))
    for r in rows:
        r["channel_cn"] = notify.CHANNEL_CN.get(r.get("channel") or "", r.get("channel") or "")
    return {"rows": rows}


# ------------------------------------------------------------------ 诊断
def _human_size(n: int) -> str:
    size = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} GB"


@router.get("/diagnostics")
def diagnostics(user: dict = Depends(require_config)):
    """驱动诊断：采集次数、错误数、成功率、延迟、最近错误、库体积。"""
    snap = engine.runtime.snapshot()
    rows = db.query("SELECT * FROM devices ORDER BY id")
    drv_names = {d["key"]: d["name"] for d in driver_meta()}
    out = []
    for dev in rows:
        runtime = snap["devices"].get(dev["id"], {})
        stats = dict(snap["stats"].get(dev["id"], {}))
        reads = int(stats.get("reads", 0) or 0)
        errors = int(stats.get("errors", 0) or 0)
        total = reads + errors
        tag_count = int((db.one("SELECT COUNT(*) AS c FROM tags WHERE device_id=?", (dev["id"],)) or {}).get("c", 0))
        out.append({
            "id": dev["id"],
            "name": dev["name"],
            "driver": dev["driver"],
            "driver_name": drv_names.get(dev["driver"], dev["driver"]),
            "enabled": bool(dev["enabled"]),
            "poll_interval": dev["poll_interval"],
            "status": runtime.get("status") or ("disabled" if not dev["enabled"] else "offline"),
            "error": runtime.get("error") or "",
            "last_ok": runtime.get("last_ok") or dev.get("last_ok") or 0,
            "points": runtime.get("points") or tag_count,
            "tag_count": tag_count,
            "reads": reads,
            "errors": errors,
            "success_rate": round(reads * 100.0 / total, 1) if total else None,
            "latency": stats.get("latency"),
            "latency_avg": stats.get("latency_avg"),
            "latency_max": stats.get("latency_max"),
            "last_cycle": stats.get("last_cycle"),
            "last_error": stats.get("last_error") or dev.get("last_error") or "",
            "since": stats.get("since") or 0,
            "samples": stats.get("samples") or [],
            "config": _device_out(dev)["config"],
        })
    history_rows = int((db.one("SELECT COUNT(*) AS c FROM history") or {}).get("c", 0))
    oldest = db.one("SELECT MIN(ts) AS t FROM history") or {}
    try:
        # WAL 模式下新数据先在 -wal 里，只统计主文件会严重偏小
        db_size = sum(
            p.stat().st_size for p in (DB_PATH, DB_PATH.with_name(DB_PATH.name + "-wal"),
                                       DB_PATH.with_name(DB_PATH.name + "-shm"))
            if p.exists()
        )
    except OSError:
        db_size = 0
    return {
        "devices": out,
        "summary": {
            "reads": sum(int(d.get("reads") or 0) for d in out),
            "errors": sum(int(d.get("errors") or 0) for d in out),
            "online": sum(1 for d in out if d.get("status") == "online"),
            "total": len(out),
        },
        "system": {
            "version": APP_VERSION,
            "uptime": int(time.time() - START_TS),
            "history_rows": history_rows,
            "history_oldest": oldest.get("t") or 0,
            "history_days": db.get_setting("history_days", "30"),
            "record_interval": db.get_setting("record_interval", "5"),
            "db_size": db_size,
            "db_size_human": _human_size(db_size),
            "queue": engine.runtime.history_q.qsize(),
            "tags": int((db.one("SELECT COUNT(*) AS c FROM tags") or {}).get("c", 0)),
            "devices": len(rows),
            "os": f"{platform.system()} {platform.release()}",
            "python": platform.python_version(),
        },
    }


# ------------------------------------------------------------------ 行业模板
@router.get("/templates")
def list_templates():
    return {"templates": templates.catalog()}


@router.post("/screens/from-template")
def screen_from_template(body: TemplateIn, user: dict = Depends(require_config)):
    tpl = templates.get(body.template)
    if not tpl:
        raise HTTPException(status_code=404, detail="模板不存在")
    max_id = int((db.one("SELECT COALESCE(MAX(id),0) AS m FROM screens") or {}).get("m", 0))
    max_sort = int((db.one("SELECT COALESCE(MAX(sort),0) AS m FROM screens") or {}).get("m", 0))
    sid = max_id + 1
    title = body.title or tpl.get("title") or tpl["name"]
    db.execute(
        "INSERT INTO screens(id,name,title,subtitle,options,sort) VALUES(?,?,?,?,?,?)",
        (sid, body.name or tpl["name"], title, tpl.get("subtitle") or "",
         json.dumps({"rotate": 0, "cols": 12, "rows": 8}, ensure_ascii=False), max_sort + 1),
    )
    tags = [_tag_out(r) for r in db.query("SELECT * FROM tags ORDER BY device_id, sort, id")]
    bound, total = 0, 0
    for sort, w in enumerate(tpl["widgets"]):
        tag_ids = templates.pick_tags(w, tags) if body.bind else []
        total += 1
        if tag_ids:
            bound += 1
        db.execute(
            "INSERT INTO widgets(screen_id,type,title,subtitle,tags,options,x,y,w,h,"
            "px_x,px_y,px_w,px_h,z,locked,hidden,group_id,sort)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, w["type"], w.get("title", ""), w.get("subtitle", ""), json.dumps(tag_ids),
             json.dumps(w.get("options") or {}, ensure_ascii=False), 0, 0, 1, 1,
             int(w.get("px_x", 0)), int(w.get("px_y", 0)), int(w.get("px_w", 300)),
             int(w.get("px_h", 160)), int(w.get("z", 0)), 0, 0, "", sort),
        )
    db.oplog(kind="config", username=user["u"], ok=True,
             message=f"按模板「{tpl['name']}」新建屏幕 {sid}（绑定 {bound}/{total} 个组件）")
    _bump_layout()
    return {"id": sid, "bound": bound, "total": total}


# ------------------------------------------------------------------ 建屏向导 / 屏幕规格
@router.post("/wizard/preview")
def wizard_preview(body: WizardIn, user: dict = Depends(require_config)):
    try:
        return wizard.preview(body.template_id, body.device_ids or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/wizard/create")
def wizard_create(body: WizardIn, user: dict = Depends(require_config)):
    try:
        result = wizard.create_from_template(body.template_id, body.device_ids or None,
                                             body.name, body.title, body.subtitle, user["u"])
        _bump_layout()
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/screens/from-spec")
def screen_from_spec(body: SpecIn, user: dict = Depends(require_config)):
    """按「屏幕规格 JSON」建屏；dry_run=true 只校验并返回统计，不落库。"""
    try:
        if body.dry_run:
            data = wizard.normalize_spec(body.spec, body.device_ids or None)
            bound = sum(1 for w in data["widgets"] if w["tag_ids"])
            return {"ok": True, "dry_run": True, "screen": data["screen"],
                    "widgets": len(data["widgets"]), "bound": bound, "warnings": data["warnings"]}
        result = wizard.create_from_spec(body.spec, user["u"], body.device_ids or None)
        _bump_layout()
        return result
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/wizard/ai-prompt")
def wizard_ai_prompt(scene: str = "", device_id: list[int] = Query(default=[]),
                     user: dict = Depends(require_config)):
    """返回可直接粘贴给任意大模型的提示词（内置当前点位表），不保存、不使用任何 Key。"""
    return wizard.ai_prompt(device_id or None, scene)


# ------------------------------------------------------------------ 脚本（NE Script）
def _script_out(row: dict) -> dict:
    item = dict(row)
    item["enabled"] = bool(item.get("enabled"))
    item["trigger_name"] = scripting.TRIGGERS.get(item.get("trigger") or "", item.get("trigger") or "")
    item["edge_name"] = scripting.EDGES.get(item.get("edge") or "", item.get("edge") or "")
    tag = db.one("SELECT name FROM tags WHERE id=?", (item.get("tag_id"),)) if item.get("tag_id") else None
    item["tag_name"] = (tag or {}).get("name", "")
    return item


def _clean_script(body: ScriptIn) -> dict:
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="脚本名称不能为空")
    if body.trigger not in scripting.TRIGGERS:
        raise HTTPException(status_code=400, detail="触发方式只能是 start / timer / tag / alarm")
    if body.edge not in scripting.EDGES:
        raise HTTPException(status_code=400, detail="变化方向只能是 any / rise / fall")
    interval = max(1, min(int(body.interval_sec or 60), 86400))
    tag_id = body.tag_id
    if body.trigger == "tag":
        if not tag_id or not db.one("SELECT id FROM tags WHERE id=?", (tag_id,)):
            raise HTTPException(status_code=400, detail="「点位变化」触发需要选择一个存在的点位")
    else:
        tag_id = None
    ok, err = scripting.validate_code(body.code or "")
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {
        "name": name[:60], "description": (body.description or "")[:300],
        "trigger": body.trigger, "interval_sec": interval, "tag_id": tag_id,
        "edge": body.edge, "code": body.code, "enabled": 1 if body.enabled else 0,
        "sort": int(body.sort or 0),
    }


@router.get("/scripts")
def list_scripts(user: dict = Depends(require_config)):
    rows = db.query("SELECT * FROM scripts ORDER BY sort, id")
    return {
        "scripts": [_script_out(r) for r in rows],
        "triggers": [{"value": k, "label": v} for k, v in scripting.TRIGGERS.items()],
        "edges": [{"value": k, "label": v} for k, v in scripting.EDGES.items()],
        "examples": scripting.EXAMPLES,
        "timeout": scripting.TIMEOUT_SEC,
    }


@router.post("/scripts")
def create_script(body: ScriptIn, user: dict = Depends(require_config)):
    data = _clean_script(body)
    data["created_at"] = int(time.time())
    sid = db.execute(
        "INSERT INTO scripts(name,description,trigger,interval_sec,tag_id,edge,code,enabled,sort,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (data["name"], data["description"], data["trigger"], data["interval_sec"], data["tag_id"],
         data["edge"], data["code"], data["enabled"], data["sort"], data["created_at"]),
    )
    scripting.manager.reload()
    db.oplog(kind="config", username=user["u"], ok=True, message=f"新建脚本「{data['name']}」（{data['trigger']}）")
    return _script_out(db.one("SELECT * FROM scripts WHERE id=?", (sid,)))


@router.put("/scripts/{sid}")
def update_script(sid: int, body: ScriptIn, user: dict = Depends(require_config)):
    if not db.one("SELECT id FROM scripts WHERE id=?", (sid,)):
        raise HTTPException(status_code=404, detail="脚本不存在")
    data = _clean_script(body)
    db.execute(
        "UPDATE scripts SET name=?,description=?,trigger=?,interval_sec=?,tag_id=?,edge=?,code=?,enabled=?,sort=?"
        " WHERE id=?",
        (data["name"], data["description"], data["trigger"], data["interval_sec"], data["tag_id"],
         data["edge"], data["code"], data["enabled"], data["sort"], sid),
    )
    scripting.manager.reload()
    db.oplog(kind="config", username=user["u"], ok=True,
             message=f"修改脚本「{data['name']}」（{'启用' if data['enabled'] else '停用'}）")
    return _script_out(db.one("SELECT * FROM scripts WHERE id=?", (sid,)))


@router.delete("/scripts/{sid}")
def delete_script(sid: int, user: dict = Depends(require_config)):
    row = db.one("SELECT name FROM scripts WHERE id=?", (sid,))
    if not row:
        raise HTTPException(status_code=404, detail="脚本不存在")
    db.execute("DELETE FROM scripts WHERE id=?", (sid,))
    scripting.manager.reload()
    db.oplog(kind="config", username=user["u"], ok=True, message=f"删除脚本「{row['name']}」")
    return {"ok": True}


@router.post("/scripts/{sid}/run")
def run_script(sid: int, body: ScriptRunIn, user: dict = Depends(require_config)):
    """手动试运行：默认只跑逻辑不写值（apply=false），要真写必须显式 apply=true。"""
    try:
        return scripting.manager.run_now(sid, user, bool(body.apply))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/scripts/validate")
def validate_script(body: CodeIn, user: dict = Depends(require_config)):
    ok, err = scripting.validate_code(body.code or "")
    return {"ok": ok, "error": err}


@router.get("/scripts/logs")
def script_logs(limit: int = 30, user: dict = Depends(require_config)):
    limit = max(1, min(int(limit or 30), 200))
    rows = db.query("SELECT * FROM oplogs WHERE kind='script' ORDER BY id DESC LIMIT ?", (limit,))
    return {"rows": rows}


# ------------------------------------------------------------------ 系统
@router.get("/settings")
def get_settings():
    return {r["key"]: r["value"] for r in db.query("SELECT * FROM settings")}


@router.put("/settings")
def put_settings(body: SettingsIn, user: dict = Depends(require_config)):
    for key, value in body.values.items():
        db.set_setting(key, str(value))
    return {"ok": True}


@router.get("/system/info")
def system_info():
    snap = engine.runtime.snapshot()
    online = sum(1 for d in snap["devices"].values() if d.get("status") == "online")
    return {
        "version": APP_VERSION,
        "uptime": int(time.time() - START_TS),
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "drivers": [d["name"] for d in driver_meta()],
        "devices": len(snap["devices"]),
        "devices_online": online,
        "tags": len(db.query("SELECT id FROM tags")),
        "alarms": len(snap["alarms"]),
        "history_rows": db.one("SELECT COUNT(*) AS c FROM history")["c"],
    }


def _backup_payload() -> dict:
    """完整可迁移配置；历史、报警、日志和用户凭据不打包。"""
    screens = []
    for r in db.query("SELECT * FROM screens ORDER BY sort, id"):
        try:
            options = json.loads(r.get("options") or "{}")
        except json.JSONDecodeError:
            options = {}
        screens.append({"id": r["id"], "name": r["name"], "title": r["title"],
                        "subtitle": r.get("subtitle") or "", "options": options,
                        "sort": r.get("sort") or 0, "allowed_roles": r.get("allowed_roles") or ""})
    templates_out = []
    for r in db.query("SELECT * FROM tag_templates ORDER BY id"):
        try:
            payload = json.loads(r.get("payload") or "{}")
        except json.JSONDecodeError:
            payload = {}
        templates_out.append({"id": r["id"], "name": r["name"], "kind": r.get("kind") or "tags",
                              "note": r.get("note") or "", "payload": payload,
                              "created_at": r.get("created_at") or 0})
    script_cols = ("id", "name", "description", "trigger", "interval_sec", "tag_id", "edge",
                   "code", "enabled", "sort", "created_at")
    scripts_out = [{k: r.get(k) for k in script_cols}
                   for r in db.query("SELECT * FROM scripts ORDER BY sort, id")]
    return {
        "format": "ne-view-config", "version": 2, "app_version": APP_VERSION,
        "created_at": int(time.time()),
        "devices": [_device_out(r) for r in db.query("SELECT * FROM devices ORDER BY id")],
        "tags": [_tag_out(r) for r in db.query("SELECT * FROM tags ORDER BY device_id, sort, id")],
        "screens": screens,
        "widgets": [_widget_out(r) for r in db.query("SELECT * FROM widgets ORDER BY id")],
        "settings": {r["key"]: r["value"] for r in db.query("SELECT * FROM settings")},
        "scripts": scripts_out,
        "tag_templates": templates_out,
        "notes": "包含设备连接与推送配置，可能含密码/Webhook，请妥善保管；不含用户、历史、报警与日志。",
    }


@router.get("/backup")
def backup(user: dict = Depends(require_config)):
    return _backup_payload()


def _int_id(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"无效 ID：{value}") from exc


def _json_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _remap_widget_options(options: dict, tag_map: dict[int, int], screen_map: dict[int, int],
                          widget_map: dict[int, int], script_map: dict[int, int],
                          warnings: list[str]) -> dict:
    """迁移槽位与事件链里的点位/屏幕/组件/脚本引用，失效引用宁可留空也不错写。"""
    opts = json.loads(json.dumps(options or {}, ensure_ascii=False))
    slots = opts.get("slots")
    if isinstance(slots, dict):
        for key, value in list(slots.items()):
            if value in (None, ""):
                continue
            new_id = tag_map.get(_int_id(value))
            if new_id:
                slots[key] = str(new_id)
            else:
                slots[key] = ""
                warnings.append(f"设备面板槽位 {key} 的原点位不存在，已留空")
    events = opts.get("events")
    if isinstance(events, dict):
        for event_name, actions in list(events.items()):
            if not isinstance(actions, list):
                continue
            cleaned = []
            for action in actions:
                if not isinstance(action, dict):
                    continue
                act = action.get("act")
                field, mapping = "", {}
                if act in ("write", "pulse", "hold", "release"):
                    field, mapping = "tag", tag_map
                elif act == "nav":
                    field, mapping = "screen", screen_map
                elif act in ("show", "hide"):
                    field, mapping = "widget", widget_map
                elif act == "script":
                    field, mapping = "id", script_map
                if field:
                    new_id = mapping.get(_int_id(action.get(field)))
                    if not new_id:
                        warnings.append(f"事件 {event_name}/{act} 的目标不存在，已移除该动作")
                        continue
                    action[field] = new_id
                cleaned.append(action)
            events[event_name] = cleaned
    return opts


def _restore_transaction(body: dict) -> tuple[dict, list[str]]:
    """在一个 SQLite 事务里替换全部配置，任何一步失败都整体回滚。"""
    warnings: list[str] = []
    conn = db.conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for table in ("widgets", "screens", "tags", "devices", "scripts", "tag_templates", "settings"):
            conn.execute(f"DELETE FROM {table}")

        device_map: dict[int, int] = {}
        for dev in body.get("devices") or []:
            old_id = _int_id(dev.get("id"))
            cur = conn.execute(
                "INSERT INTO devices(name,driver,config,poll_interval,enabled,created_at) VALUES(?,?,?,?,?,?)",
                (dev.get("name"), dev.get("driver"),
                 json.dumps(_json_dict(dev.get("config")), ensure_ascii=False),
                 float(dev.get("poll_interval") or 1.0), int(bool(dev.get("enabled", True))),
                 int(dev.get("created_at") or time.time())),
            )
            device_map[old_id] = int(cur.lastrowid)

        tag_defaults = {
            "name": "", "address": "", "kind": "device", "expr": "", "data_type": "auto",
            "word_order": "auto", "scale": 1, "offset": 0, "decimals": 2, "unit": "",
            "length": 0, "writable": 0, "write_roles": "", "record": 1, "sim": "",
            "alarm_enabled": 1, "alarm_hihi": None, "alarm_high": None, "alarm_low": None,
            "alarm_lolo": None, "alarm_delay": 0, "alarm_deadband": 0, "sort": 0,
        }
        tag_map: dict[int, int] = {}
        for tag in body.get("tags") or []:
            old_id = _int_id(tag.get("id"))
            kind = str(tag.get("kind") or "device")
            old_device = _int_id(tag.get("device_id"))
            new_device = 0 if kind == "virtual" or old_device == 0 else device_map.get(old_device)
            if new_device is None:
                warnings.append(f"点位 {tag.get('name') or old_id} 的所属设备不存在，已跳过")
                continue
            values = []
            for col in TAG_COLUMNS:
                value = tag.get(col, tag_defaults[col])
                if value is None and tag_defaults[col] is not None:
                    value = tag_defaults[col]
                if col == "write_roles":
                    value = _clean_roles(value)
                if col == "kind" and new_device == 0:
                    value = "virtual"
                values.append(int(value) if isinstance(value, bool) else value)
            marks = ",".join(["?"] * (len(TAG_COLUMNS) + 1))
            cur = conn.execute(f"INSERT INTO tags(device_id,{','.join(TAG_COLUMNS)}) VALUES({marks})",
                               [new_device] + values)
            tag_map[old_id] = int(cur.lastrowid)

        raw_screens = body.get("screens")
        if not isinstance(raw_screens, list) or not raw_screens:
            legacy = body.get("screen")
            raw_screens = [legacy] if isinstance(legacy, dict) else []
        if not raw_screens:
            raw_screens = [{"id": 1, "name": "主监控屏", "title": "NE 工业数据大屏", "options": {}}]
        screen_map: dict[int, int] = {}
        for index, screen in enumerate(raw_screens):
            old_id = _int_id(screen.get("id")) or index + 1
            cur = conn.execute(
                "INSERT INTO screens(name,title,subtitle,options,sort,allowed_roles) VALUES(?,?,?,?,?,?)",
                (screen.get("name") or f"第 {index + 1} 屏", screen.get("title") or "NE 工业数据大屏",
                 screen.get("subtitle") or "", json.dumps(_json_dict(screen.get("options")), ensure_ascii=False),
                 int(screen.get("sort") or index + 1), _clean_roles(screen.get("allowed_roles"))),
            )
            screen_map[old_id] = int(cur.lastrowid)

        script_map: dict[int, int] = {}
        for script in body.get("scripts") or []:
            old_id = _int_id(script.get("id"))
            old_tag = _int_id(script.get("tag_id"))
            new_tag = tag_map.get(old_tag) if old_tag else None
            if old_tag and not new_tag:
                warnings.append(f"脚本 {script.get('name') or old_id} 的触发点位不存在，已停用")
            cur = conn.execute(
                "INSERT INTO scripts(name,description,trigger,interval_sec,tag_id,edge,code,enabled,sort,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (script.get("name") or "未命名脚本", script.get("description") or "",
                 script.get("trigger") or "timer", int(script.get("interval_sec") or 60), new_tag,
                 script.get("edge") or "any", script.get("code") or "",
                 int(bool(script.get("enabled", True))) if new_tag or not old_tag else 0,
                 int(script.get("sort") or 0), int(script.get("created_at") or time.time())),
            )
            script_map[old_id] = int(cur.lastrowid)

        for tpl in body.get("tag_templates") or []:
            conn.execute(
                "INSERT INTO tag_templates(name,kind,note,payload,created_at) VALUES(?,?,?,?,?)",
                (tpl.get("name") or "未命名模板", tpl.get("kind") or "tags", tpl.get("note") or "",
                 json.dumps(_json_dict(tpl.get("payload")), ensure_ascii=False),
                 int(tpl.get("created_at") or time.time())),
            )

        widget_map: dict[int, int] = {}
        pending_options: list[tuple[int, dict]] = []
        for widget in body.get("widgets") or []:
            old_id = _int_id(widget.get("id"))
            old_screen = _int_id(widget.get("screen_id")) or 1
            new_screen = screen_map.get(old_screen)
            if not new_screen:
                new_screen = next(iter(screen_map.values()))
            old_tags = widget.get("tags") or []
            if not isinstance(old_tags, list):
                old_tags = []
            new_tags = [tag_map[t] for t in (_int_id(x) for x in old_tags) if t in tag_map]
            cur = conn.execute(
                "INSERT INTO widgets(screen_id,type,title,subtitle,tags,options,x,y,w,h,"
                "px_x,px_y,px_w,px_h,z,locked,hidden,group_id,sort)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_screen, widget.get("type") or "kpi", widget.get("title") or "",
                 widget.get("subtitle") or "", json.dumps(new_tags), "{}", widget.get("x") or 0,
                 widget.get("y") or 0, widget.get("w") or 3, widget.get("h") or 2,
                 int(widget.get("px_x") or 0), int(widget.get("px_y") or 0),
                 int(widget.get("px_w") or 0), int(widget.get("px_h") or 0),
                 int(widget.get("z") or 0), int(bool(widget.get("locked"))),
                 int(bool(widget.get("hidden"))), widget.get("group_id") or "",
                 int(widget.get("sort") or 0)),
            )
            new_id = int(cur.lastrowid)
            widget_map[old_id] = new_id
            pending_options.append((new_id, _json_dict(widget.get("options"))))
        for new_id, options in pending_options:
            mapped = _remap_widget_options(options, tag_map, screen_map, widget_map, script_map, warnings)
            conn.execute("UPDATE widgets SET options=? WHERE id=?",
                         (json.dumps(mapped, ensure_ascii=False), new_id))

        settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
        for key, value in settings.items():
            if key == "layout_version":
                continue
            conn.execute("INSERT INTO settings(key,value) VALUES(?,?)", (str(key), str(value)))
        for key, value in db.DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (key, value))
        conn.commit()
        counts = {name: int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
                  for name in ("devices", "tags", "screens", "widgets", "scripts", "tag_templates", "settings")}
        return counts, warnings
    except Exception:
        conn.rollback()
        raise


@router.post("/restore")
def restore(body: dict, user: dict = Depends(require_config)):
    """完整恢复设备、点位、全部大屏、脚本和模板；先自动备份，失败不破坏原库。"""
    if not isinstance(body, dict) or not isinstance(body.get("devices"), list):
        raise HTTPException(status_code=400, detail="配置文件格式不正确：devices 必须是数组")
    if body.get("widgets") is not None and not isinstance(body.get("widgets"), list):
        raise HTTPException(status_code=400, detail="配置文件格式不正确：widgets 必须是数组")

    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    try:
        previous_layout = int(db.get_setting("layout_version", "0") or 0)
    except (TypeError, ValueError):
        previous_layout = 0
    pre_name = f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.json"
    (backup_dir / pre_name).write_text(
        json.dumps(_backup_payload(), ensure_ascii=False, indent=2), encoding="utf-8")

    scripting.manager.stop()
    engine.runtime.stop()
    try:
        counts, warnings = _restore_transaction(body)
        with engine.runtime.lock:
            engine.runtime.values.clear()
            engine.runtime.devices.clear()
            engine.runtime.stats.clear()
            engine.runtime.alarms.clear()
    except Exception as exc:              # noqa: BLE001 - 已整体回滚，向配置员返回明确原因
        raise HTTPException(status_code=400, detail=f"导入失败，原配置未改动：{exc}") from exc
    finally:
        try:
            engine.runtime.record_interval = max(1.0, float(db.get_setting("record_interval", "5") or 5))
            engine.runtime.reload_calc()
            for dev in db.query("SELECT id FROM devices ORDER BY id"):
                engine.runtime.reload_device(int(dev["id"]))
            scripting.manager.start()
        except Exception:               # noqa: BLE001
            pass
    version = previous_layout + 1
    db.set_setting("layout_version", str(version))
    db.oplog(kind="config", username=user.get("u", ""), ok=True,
             message=f"完整恢复配置：{counts.get('screens', 0)} 屏 / {counts.get('tags', 0)} 点位")
    return {"ok": True, "counts": counts, "warnings": warnings[:100],
            "pre_restore_backup": pre_name, "layout_version": version}
