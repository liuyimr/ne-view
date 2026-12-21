"""SQLite 数据层：建库、种子数据、通用读写封装。

设计原则：单文件库 + WAL，随项目目录走，复制目录即迁移。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from typing import Any, Iterable

from .config import DB_PATH

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin',
    token_version INTEGER NOT NULL DEFAULT 0,
    last_login INTEGER,
    created_at INTEGER
);

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    driver TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    poll_interval REAL NOT NULL DEFAULT 1.0,
    enabled INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'offline',
    last_error TEXT DEFAULT '',
    last_ok INTEGER DEFAULT 0,
    created_at INTEGER
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'device',
    expr TEXT NOT NULL DEFAULT '',
    data_type TEXT NOT NULL DEFAULT 'auto',
    word_order TEXT NOT NULL DEFAULT 'auto',
    scale REAL NOT NULL DEFAULT 1,
    offset REAL NOT NULL DEFAULT 0,
    decimals INTEGER NOT NULL DEFAULT 2,
    unit TEXT DEFAULT '',
    length INTEGER DEFAULT 0,
    writable INTEGER DEFAULT 0,
    write_roles TEXT DEFAULT '',
    record INTEGER DEFAULT 1,
    sim TEXT DEFAULT '',
    alarm_enabled INTEGER DEFAULT 1,
    alarm_hihi REAL, alarm_high REAL, alarm_low REAL, alarm_lolo REAL,
    alarm_delay INTEGER DEFAULT 0,
    alarm_deadband REAL DEFAULT 0,
    sort INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tags_device ON tags(device_id);

CREATE TABLE IF NOT EXISTS tag_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'tags',
    note TEXT DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS screens (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    subtitle TEXT DEFAULT '',
    options TEXT DEFAULT '{}',
    sort INTEGER DEFAULT 0,
    allowed_roles TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS widgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id INTEGER NOT NULL DEFAULT 1,
    type TEXT NOT NULL,
    title TEXT DEFAULT '',
    subtitle TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    options TEXT DEFAULT '{}',
    x INTEGER DEFAULT 0, y INTEGER DEFAULT 0,
    w INTEGER DEFAULT 3, h INTEGER DEFAULT 2,
    px_x INTEGER DEFAULT 0, px_y INTEGER DEFAULT 0,
    px_w INTEGER DEFAULT 0, px_h INTEGER DEFAULT 0,
    z INTEGER DEFAULT 0,
    locked INTEGER DEFAULT 0,
    hidden INTEGER DEFAULT 0,
    group_id TEXT DEFAULT '',
    sort INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_widgets_screen ON widgets(screen_id);

CREATE TABLE IF NOT EXISTS history (
    tag_id INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    value REAL
);
CREATE INDEX IF NOT EXISTS idx_history_tag_ts ON history(tag_id, ts);

CREATE TABLE IF NOT EXISTS alarms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_id INTEGER,
    device_id INTEGER,
    level TEXT,
    message TEXT,
    value REAL,
    ts INTEGER,
    cleared_at INTEGER,
    ack INTEGER DEFAULT 0,
    ack_at INTEGER DEFAULT 0,
    ack_by TEXT DEFAULT '',
    priority INTEGER DEFAULT 2,
    shelved_until INTEGER DEFAULT 0,
    shelve_by TEXT DEFAULT '',
    shelve_reason TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_alarms_active ON alarms(cleared_at);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS notify_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    channel TEXT DEFAULT '',
    ok INTEGER DEFAULT 1,
    title TEXT DEFAULT '',
    detail TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_notify_ts ON notify_log(ts);

CREATE TABLE IF NOT EXISTS scripts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    trigger TEXT DEFAULT 'timer',
    interval_sec INTEGER DEFAULT 60,
    tag_id INTEGER,
    edge TEXT DEFAULT 'any',
    code TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1,
    last_run INTEGER DEFAULT 0,
    last_status TEXT DEFAULT '',
    last_message TEXT DEFAULT '',
    last_ms INTEGER DEFAULT 0,
    sort INTEGER DEFAULT 0,
    created_at INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS oplogs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    kind TEXT DEFAULT 'write',
    username TEXT DEFAULT '',
    tag_id INTEGER,
    tag_name TEXT DEFAULT '',
    device_name TEXT DEFAULT '',
    value TEXT DEFAULT '',
    ok INTEGER DEFAULT 1,
    message TEXT DEFAULT '',
    ip TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_oplogs_ts ON oplogs(ts);
"""

DEFAULT_SETTINGS = {
    "site_title": "新易科技 · 智能制造监控中心",
    "site_subtitle": "NEWE INDUSTRIAL DATA CENTER",
    "refresh_ms": "1000",
    "history_days": "30",
    "record_interval": "5",
    "grid_cols": "12",
}


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(str(DB_PATH), timeout=20, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA busy_timeout=8000")
        c.execute("PRAGMA foreign_keys=ON")
        _local.c = c
    return c


def query(sql: str, args: Iterable[Any] = ()) -> list[dict]:
    cur = conn().execute(sql, tuple(args))
    return [dict(r) for r in cur.fetchall()]


def one(sql: str, args: Iterable[Any] = ()) -> dict | None:
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql: str, args: Iterable[Any] = ()) -> int:
    c = conn()
    cur = c.execute(sql, tuple(args))
    c.commit()
    return cur.lastrowid


def execute_many(sql: str, seq: Iterable[Iterable[Any]]) -> None:
    c = conn()
    c.executemany(sql, [tuple(x) for x in seq])
    c.commit()


# ---------------------------------------------------------------- 密码

def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120_000)
    return h.hex(), salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    h, _ = hash_password(password, salt)
    return secrets.compare_digest(h, password_hash)


# ---------------------------------------------------------------- 初始化

def _expected_columns() -> dict[str, list[str]]:
    """从 SCHEMA 里解析出每张表的列定义（用于老库自动补列）。"""
    import re

    out: dict[str, list[str]] = {}
    for name, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\n\);", SCHEMA, re.S):
        parts, cur, depth = [], "", 0
        for ch in body:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
        defs = []
        for part in parts:
            part = part.strip().replace("\n", " ")
            if not part or part.upper().startswith(("FOREIGN", "PRIMARY KEY", "UNIQUE", "CHECK")):
                continue
            if "PRIMARY KEY" in part.upper():
                continue
            if "DEFAULT" not in part.upper() and "NOT NULL" in part.upper():
                part += " DEFAULT ''" if "TEXT" in part.upper() else " DEFAULT 0"
            defs.append(part)
        out[name] = defs
    return out


def _migrate(c: sqlite3.Connection) -> None:
    """给旧版本的库补上新增的列，避免升级后报 no such column。"""
    for table, defs in _expected_columns().items():
        try:
            have = {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            continue
        for definition in defs:
            col = definition.split()[0].strip('"')
            if col in have:
                continue
            try:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
            except sqlite3.Error:
                pass


def init_db() -> None:
    c = conn()
    c.executescript(SCHEMA)
    c.commit()
    _migrate(c)
    c.commit()

    for k, v in DEFAULT_SETTINGS.items():
        c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?,?)", (k, v))

    if not one("SELECT id FROM users LIMIT 1"):
        pw, salt = hash_password("admin123")
        c.execute(
            "INSERT INTO users(username, password_hash, salt, role, created_at) VALUES(?,?,?,?,?)",
            ("admin", pw, salt, "admin", int(time.time())),
        )
    if not one("SELECT id FROM screens WHERE id=1"):
        c.execute(
            "INSERT INTO screens(id, name, title, subtitle, options, sort) VALUES(1,'主屏','','',?,0)",
            (json.dumps({"cols": 12, "rows": 8}, ensure_ascii=False),),
        )
    c.commit()

    if not one("SELECT id FROM devices LIMIT 1"):
        seed_demo()
    if not one("SELECT id FROM widgets LIMIT 1"):
        seed_widgets()
    _migrate_layout(c)
    c.commit()


def seed_demo() -> None:
    """开箱即用的模拟产线，方便先看效果再接真设备（可整组删除）。"""
    devices = [
        {
            "name": "1# 装配线 · S7-1500",
            "driver": "simulator",
            "config": {},
            "poll_interval": 1.0,
            "tags": [
                ("实时产量", "count(820,0.6)", "int32", "件/h", 0, 1, "", 0),
                ("设备负载", "sine(68,14,120)", "int16", "%", 0, 1, "sine(68,14,120)", 0),
                ("主轴转速", "sine(1450,45,60)", "int16", "r/min", 0, 1, "", 0),
                ("电机温度", "sine(62,6,300)", "float32", "℃", 1, 1, "", 0),
                ("液压压力", "sine(8.4,0.5,180)", "float32", "MPa", 2, 1, "", 0),
                ("运行电流", "sine(24,4,90)", "float32", "A", 1, 1, "", 0),
                ("有功功率", "sine(52,6,100)", "float32", "kW", 1, 1, "", 0),
                ("良品率", "sine(98.6,1.2,240)", "float32", "%", 1, 1, "", 0),
                ("运行状态", "bool(0.88)", "bool", "", 0, 0, "", 0),
                ("运行使能", "const(1)", "bool", "", 0, 0, "", 1),
                ("产线设定速度", "const(1200)", "int16", "r/min", 0, 1, "", 1),
            ],
        },
        {
            "name": "2# 空压机组 · FX5U",
            "driver": "simulator",
            "config": {},
            "poll_interval": 1.0,
            "tags": [
                ("排气压力", "sine(0.72,0.04,150)", "float32", "MPa", 2, 1, "", 0),
                ("排气温度", "sine(78,5,240)", "float32", "℃", 1, 1, "", 0),
                ("机组功率", "sine(37,3,120)", "float32", "kW", 1, 1, "", 0),
                ("累计运行", "count(12030,0.02)", "float32", "h", 1, 1, "", 0),
                ("待机状态", "bool(0.25)", "bool", "", 0, 0, "", 0),
                ("机组启停", "const(1)", "bool", "", 0, 0, "", 1),
            ],
        },
        {
            "name": "3# 制冷站 · 电力仪表",
            "driver": "simulator",
            "config": {},
            "poll_interval": 1.0,
            "tags": [
                ("有功功率", "sine(126,18,60)", "float32", "kW", 1, 1, "", 0),
                ("线电压", "sine(382,4,80)", "float32", "V", 1, 1, "", 0),
                ("相电流", "sine(190,12,80)", "float32", "A", 1, 1, "", 0),
                ("今日电量", "count(820,0.08)", "float32", "kWh", 1, 1, "", 0),
            ],
        },
    ]
    now = int(time.time())
    for d in devices:
        dev_id = execute(
            "INSERT INTO devices(name, driver, config, poll_interval, enabled, created_at) VALUES(?,?,?,?,1,?)",
            (d["name"], d["driver"], json.dumps(d["config"]), d["poll_interval"], now),
        )
        sort = 0
        for name, sim, dtype, unit, dec, record, _extra, writable in d["tags"]:
            high = low = None
            if name == "电机温度":
                high, low = 85.0, 5.0
            if name == "排气压力":
                high, low = 0.85, 0.55
            execute(
                "INSERT INTO tags(device_id,name,address,data_type,decimals,unit,sim,record,"
                "alarm_high,alarm_low,sort,alarm_enabled,writable) VALUES(?,?,?,?,?,?,?,?,?,?,?,1,?)",
                (dev_id, name, sim, dtype, dec, unit, sim, record, high, low, sort, writable),
            )
            sort += 1

    # 计算点位示例：不连设备，靠其它点位算出来（演示用，可随手删掉）
    calc_rows = [
        ("综合效率", "round(tag(\"1# 装配线 · S7-1500.良品率\") * "
                    "tag(\"1# 装配线 · S7-1500.设备负载\") / 100, 1)", "%", 1, None),
        ("空压机压力裕度", "round(0.85 - tag(\"2# 空压机组 · FX5U.排气压力\"), 3)", "MPa", 3, 0.25),
    ]
    for sort, (name, expr, unit, dec, high) in enumerate(calc_rows):
        execute(
            "INSERT INTO tags(device_id,name,address,kind,expr,data_type,decimals,unit,record,"
            "sort,alarm_enabled,alarm_high,writable) VALUES(0,?,'','virtual',?,'float64',?,?,1,?,?,?,0)",
            (name, expr, dec, unit, sort, 1 if high is not None else 0, high),
        )


def seed_widgets() -> None:
    tags = query("SELECT id, name, device_id FROM tags")
    by_name = {(t["device_id"], t["name"]): t["id"] for t in tags}

    def tid(dev_index: int, name: str):
        devs = query("SELECT id FROM devices ORDER BY id")
        if dev_index >= len(devs):
            return None
        return by_name.get((devs[dev_index]["id"], name))

    d1 = [tid(0, n) for n in ("电机温度", "液压压力", "运行电流")]
    rows = [
        # type, title, subtitle, tags, options, x, y, w, h
        ("kpi", "实时产量", "件 / 小时", [tid(0, "实时产量")], {"unit": "件/h", "color": "#22d3ee", "decimals": 0}, 0, 0, 3, 1),
        ("kpi", "良品率", "在线检测", [tid(0, "良品率")], {"unit": "%", "color": "#34d399", "decimals": 1, "target": 98}, 3, 0, 3, 1),
        ("kpi", "总有功功率", "三站合计", [tid(0, "有功功率"), tid(1, "机组功率"), tid(2, "有功功率")], {"unit": "kW", "color": "#f59e0b", "decimals": 1, "sum": True}, 6, 0, 3, 1),
        ("kpi", "活动报警", "实时", [], {"unit": "条", "color": "#f43f5e", "decimals": 0, "source": "alarms"}, 9, 0, 3, 1),
        ("line", "关键参数实时趋势", "最近 5 分钟", d1, {"smooth": True, "area": True}, 0, 1, 6, 3),
        ("gauge", "设备综合负载", "1# 装配线", [tid(0, "设备负载")], {"min": 0, "max": 100, "unit": "%"}, 6, 1, 3, 3),
        ("pie", "功率分布", "实时 kW", [tid(0, "有功功率"), tid(1, "机组功率"), tid(2, "有功功率")], {"unit": "kW"}, 9, 1, 3, 3),
        ("bar", "各站功率对比", "实时功率 kW", [tid(0, "有功功率"), tid(1, "机组功率"), tid(2, "有功功率")], {"unit": "kW"}, 0, 4, 3, 3),
        ("control", "点位控制", "登录后可下发", [tid(0, "运行使能"), tid(0, "产线设定速度"), tid(1, "机组启停")], {}, 3, 4, 3, 3),
        ("table", "实时数据总览", "全量点位", [tid(0, n) for n in ("主轴转速", "电机温度", "液压压力", "运行电流", "良品率")] + [tid(1, "排气压力"), tid(1, "排气温度")], {}, 6, 4, 3, 3),
        ("alarms", "实时报警", "按等级排序", [], {}, 9, 4, 3, 3),
        ("status", "设备运行状态", "采集链路", [], {}, 0, 7, 12, 1),
    ]
    for sort, (typ, title, sub, tag_list, opts, x, y, w, h) in enumerate(rows):
        execute(
            "INSERT INTO widgets(screen_id,type,title,subtitle,tags,options,x,y,w,h,sort)"
            " VALUES(1,?,?,?,?,?,?,?,?,?,?)",
            (
                typ,
                title,
                sub,
                json.dumps([t for t in tag_list if t], ensure_ascii=False),
                json.dumps(opts, ensure_ascii=False),
                x, y, w, h, sort,
            ),
        )


# ---------------------------------------------------------------- 布局换算
DESIGN_W, DESIGN_H = 1920, 1080
GRID_TOP, GRID_PAD, GRID_GAP, GRID_ROW, GRID_COLS = 112, 20, 14, 105, 12


def col_width() -> float:
    return (DESIGN_W - GRID_PAD * 2 - GRID_GAP * (GRID_COLS - 1)) / GRID_COLS


def px_from_grid(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    """老版本的 12×8 网格坐标 → 新的像素坐标（编辑器和前端都按像素走）。"""
    col = col_width()
    return (
        round(GRID_PAD + x * (col + GRID_GAP)),
        round(GRID_TOP + y * (GRID_ROW + GRID_GAP)),
        round(w * col + (w - 1) * GRID_GAP),
        round(h * GRID_ROW + (h - 1) * GRID_GAP),
    )


def _migrate_layout(c: sqlite3.Connection) -> None:
    """把还没有像素坐标的历史组件按网格换算一次，之后一切以像素为准。"""
    try:
        rows = c.execute("SELECT id,x,y,w,h,px_w,px_h FROM widgets").fetchall()
    except sqlite3.Error:
        return
    for r in rows:
        if (r["px_w"] or 0) > 0 and (r["px_h"] or 0) > 0:
            continue
        px = px_from_grid(r["x"] or 0, r["y"] or 0, max(1, r["w"] or 3), max(1, r["h"] or 2))
        c.execute("UPDATE widgets SET px_x=?,px_y=?,px_w=?,px_h=? WHERE id=?", (*px, r["id"]))
    c.execute("UPDATE screens SET sort=id WHERE sort IS NULL")


def get_setting(key: str, default: str = "") -> str:
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def oplog(kind: str = "write", username: str = "", tag_id: int | None = None,
          tag_name: str = "", device_name: str = "", value: Any = "",
          ok: bool = True, message: str = "", ip: str = "") -> None:
    """操作审计：写值、登录等关键动作留痕，后台可查可导出。"""
    try:
        execute(
            "INSERT INTO oplogs(ts,kind,username,tag_id,tag_name,device_name,value,ok,message,ip)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (int(time.time()), kind, username or "", tag_id, tag_name or "", device_name or "",
             "" if value is None else str(value), 1 if ok else 0, message or "", ip or ""),
        )
    except Exception:                       # noqa: BLE001 —— 审计失败不能影响主流程
        pass


def set_setting(key: str, value: str) -> None:
    execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )