"""点位批量导入导出与点位/设备模板。

CSV 用中文表头，Excel / WPS 双击就能改；导出带 UTF-8 BOM，导入对表头顺序不敏感
（认列名，也兼容旧的两列写法：名称, 地址）。
"""
from __future__ import annotations

import csv
import io
import json
import time
from typing import Any

from . import calc, db

# (字段名, 表头, 别名…)
COLUMNS: list[tuple[str, str, tuple[str, ...]]] = [
    ("device", "设备", ("设备", "设备名", "device", "device_name")),
    ("name", "名称", ("名称", "点位", "点位名称", "name", "tag", "tagname")),
    ("address", "地址", ("地址", "address", "addr")),
    ("expr", "公式", ("公式", "表达式", "计算", "expr", "formula")),
    ("data_type", "类型", ("类型", "数据类型", "type", "data_type")),
    ("unit", "单位", ("单位", "unit")),
    ("decimals", "小数", ("小数", "小数位", "decimals", "decimal")),
    ("scale", "缩放", ("缩放", "缩放系数", "scale")),
    ("offset", "偏移", ("偏移", "偏移量", "offset")),
    ("writable", "可写", ("可写", "允许写入", "writable", "write")),
    ("record", "记录", ("记录", "记录历史", "record", "history")),
    ("alarm_enabled", "报警", ("报警", "报警开关", "alarm", "alarm_enabled")),
    ("alarm_hihi", "高高限", ("高高限", "alarm_hihi", "hihi")),
    ("alarm_high", "高限", ("高限", "alarm_high", "high")),
    ("alarm_low", "低限", ("低限", "alarm_low", "low")),
    ("alarm_lolo", "低低限", ("低低限", "alarm_lolo", "lolo")),
    ("alarm_delay", "报警延时", ("报警延时", "延时", "alarm_delay", "delay")),
    ("alarm_deadband", "回差", ("回差", "alarm_deadband", "deadband")),
]

HEADER = [c[1] for c in COLUMNS]
_FIELD_ALIAS = {alias.lower(): c[0] for c in COLUMNS for alias in c[2]}


def _cell(row: dict, key: str) -> str:
    return str(row.get(key) or "").strip()


def _flag(value: Any, default: bool = True) -> bool:
    s = str(value or "").strip().lower()
    if s in ("", "-", "空"):
        return default
    return s not in ("0", "0.0", "false", "none", "null", "no", "off", "否", "关", "无")


def _num(value: Any, default: Any = None) -> Any:
    s = str(value or "").strip()
    if s in ("", "-", "空"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def _int(value: Any, default: int = 0) -> int:
    n = _num(value, None)
    return default if n is None else int(n)


# ------------------------------------------------------------------ 导出
def export_csv(rows: list[dict], devices: dict[int, str]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HEADER)
    for r in rows:
        kind = str(r.get("kind") or "device")
        writer.writerow([
            "" if kind == "virtual" else devices.get(int(r.get("device_id") or 0), ""),
            r.get("name") or "",
            r.get("address") or "",
            r.get("expr") or "",
            r.get("data_type") or "auto",
            r.get("unit") or "",
            r.get("decimals") if r.get("decimals") is not None else 2,
            r.get("scale") if r.get("scale") is not None else 1,
            r.get("offset") if r.get("offset") is not None else 0,
            "1" if r.get("writable") else "0",
            "1" if r.get("record") else "0",
            "1" if r.get("alarm_enabled") else "0",
            "" if r.get("alarm_hihi") is None else r["alarm_hihi"],
            "" if r.get("alarm_high") is None else r["alarm_high"],
            "" if r.get("alarm_low") is None else r["alarm_low"],
            "" if r.get("alarm_lolo") is None else r["alarm_lolo"],
            r.get("alarm_delay") or 0,
            r.get("alarm_deadband") or 0,
        ])
    return "\ufeff" + buf.getvalue()


# ------------------------------------------------------------------ 解析
def parse_csv(text: str) -> tuple[list[dict], list[str]]:
    """把 CSV 文本解析成字段字典列表，返回 (items, errors)。"""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return [], ["内容为空"]
    lines = [ln for ln in raw.split("\n") if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return [], ["内容为空"]
    # 分隔符：逗号 / 制表符 / 分号
    sample = lines[0]
    delim = "\t" if sample.count("\t") > sample.count(",") else (";" if sample.count(";") > sample.count(",") else ",")
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)
    table = [row for row in reader]
    if not table:
        return [], ["内容为空"]

    first = [str(c or "").strip().lower() for c in table[0]]
    mapped = [_FIELD_ALIAS.get(c) for c in first]
    has_header = any(k for k in mapped if k)
    items: list[dict] = []
    errors: list[str] = []
    body = table[1:] if has_header else table
    if has_header:
        keys = [k or "" for k in mapped]
    else:
        keys = ["name", "address", "data_type", "unit", "decimals"]
    base_line = 2 if has_header else 1
    for offset, row in enumerate(body):
        line_no = base_line + offset
        if not any(str(c or "").strip() for c in row):
            continue
        # 公式里带逗号又没加引号（手工改 CSV 常见）：把溢出的几列并回公式列
        if len(row) > len(keys) and "expr" in keys:
            idx = keys.index("expr")
            extra = len(row) - len(keys)
            merged = delim.join(row[idx:idx + extra + 1])
            row = row[:idx] + [merged] + row[idx + extra + 1:]
        item: dict[str, Any] = {}
        for i, cell in enumerate(row):
            if i >= len(keys) or not keys[i]:
                continue
            item[keys[i]] = str(cell or "").strip()
        if not _cell(item, "name"):
            errors.append(f"第 {line_no} 行：缺少名称")
            continue
        items.append(item)
    return items, errors


# ------------------------------------------------------------------ 导入
def normalize_item(item: dict, default_device_id: int | None) -> dict:
    """把一行文本整理成可直接落库的字段。返回 {'kind','device_id',...} 或抛 ValueError。"""
    name = _cell(item, "name")
    expr = _cell(item, "expr")
    out: dict[str, Any] = {
        "name": name,
        "data_type": _cell(item, "data_type") or "auto",
        "unit": _cell(item, "unit"),
        "decimals": max(0, min(4, _int(item.get("decimals"), 2))),
        "scale": _num(item.get("scale"), 1) or 1,
        "offset": _num(item.get("offset"), 0) or 0,
        "writable": _flag(item.get("writable"), False),
        "record": _flag(item.get("record"), True),
        "alarm_enabled": _flag(item.get("alarm_enabled"), True),
        "alarm_hihi": _num(item.get("alarm_hihi")),
        "alarm_high": _num(item.get("alarm_high")),
        "alarm_low": _num(item.get("alarm_low")),
        "alarm_lolo": _num(item.get("alarm_lolo")),
        "alarm_delay": max(0, _int(item.get("alarm_delay"), 0)),
        "alarm_deadband": max(0, _num(item.get("alarm_deadband"), 0) or 0),
    }
    if expr:
        info = calc.check(expr)
        if not info["ok"]:
            raise ValueError("公式有误：" + info["error"])
        out.update({"kind": "virtual", "device_id": 0, "address": "", "expr": expr,
                    "data_type": "float64", "writable": False})
        return out
    address = _cell(item, "address")
    if not address:
        raise ValueError("地址为空（计算点位请填「公式」列）")
    out.update({"kind": "device", "address": address, "expr": ""})
    return out


def detect_device(item: dict, devices: dict[str, int], default_device_id: int | None) -> int | None:
    name = _cell(item, "device")
    if name:
        return devices.get(name)
    return default_device_id or None


def apply_csv(text: str, default_device_id: int | None, mode: str = "append",
              normalize_address=None, dry_run: bool = False) -> dict:
    """CSV → 点位。mode=append 只新增，update 同名覆盖。

    dry_run 只做校验，返回预览，不落库。
    """
    items, errors = parse_csv(text)
    devices = {str(d["name"]): int(d["id"]) for d in db.query("SELECT id,name FROM devices")}
    created = updated = skipped = 0
    preview: list[dict] = []
    for idx, item in enumerate(items, 1):
        name = _cell(item, "name")
        try:
            data = normalize_item(item, default_device_id)
        except ValueError as exc:
            errors.append(f"{name}：{exc}")
            continue
        if data["kind"] == "device":
            device_id = detect_device(item, devices, default_device_id)
            if not device_id:
                errors.append(f"{name}：找不到设备「{_cell(item, 'device') or default_device_id}」")
                continue
            data["device_id"] = device_id
            if normalize_address:
                data["address"] = normalize_address(device_id, data["address"])
            else:
                data["address"] = str(data["address"] or "").strip()
        else:
            device_id = 0
        exists = db.one(
            "SELECT id FROM tags WHERE device_id=? AND name=?",
            (device_id, data["name"]),
        )
        action = "create"
        if exists:
            if mode != "update":
                skipped += 1
                preview.append({"name": name, "action": "skip", "device_id": device_id})
                continue
            action = "update"
        preview.append({"name": name, "action": action, "device_id": device_id,
                        "kind": data["kind"], "address": data.get("address", ""),
                        "expr": data.get("expr", "")})
        if dry_run:
            if action == "update":
                updated += 1
            else:
                created += 1
            continue
        if action == "update":
            data.pop("device_id", None)
            sets = ", ".join(f"{k}=?" for k in data)
            db.execute(f"UPDATE tags SET {sets} WHERE id=?", list(data.values()) + [exists["id"]])
            updated += 1
        else:
            sort = int((db.one("SELECT COALESCE(MAX(sort),0) AS m FROM tags WHERE device_id=?",
                               (device_id,)) or {}).get("m", 0)) + 1
            cols = ["device_id"] + list(data.keys()) + ["sort"]
            vals = [device_id] + [int(v) if isinstance(v, bool) else v for v in data.values()] + [sort]
            db.execute(f"INSERT INTO tags({','.join(cols)}) VALUES({','.join(['?'] * len(cols))})", vals)
            created += 1
    if not dry_run and (created or updated):
        for did in {p["device_id"] for p in preview if p.get("device_id")}:
            db.execute("UPDATE devices SET status=status WHERE id=?", (did,))   # 占位，保持连接活跃
    return {"created": created, "updated": updated, "skipped": skipped,
            "errors": errors[:200], "preview": preview[:200], "dry_run": dry_run,
            "total": len(items),
            "device_ids": sorted({p["device_id"] for p in preview if p.get("device_id")})}


# ------------------------------------------------------------------ 模板
def snapshot_tags(device_id: int | None, tag_ids: list[int] | None) -> list[dict]:
    """把设备点位（或指定的几个点位）抽成模板用的定义，去掉 id 与设备绑定。"""
    if tag_ids:
        marks = ",".join("?" * len(tag_ids))
        rows = db.query(f"SELECT * FROM tags WHERE id IN ({marks}) ORDER BY sort, id", tag_ids)
    elif device_id:
        rows = db.query("SELECT * FROM tags WHERE device_id=? AND kind='device' ORDER BY sort, id", (device_id,))
    else:
        rows = db.query("SELECT * FROM tags WHERE kind='device' ORDER BY device_id, sort, id")
    out = []
    for r in rows:
        out.append({
            "name": r["name"],
            "address": r.get("address") or "",
            "data_type": r.get("data_type") or "auto",
            "word_order": r.get("word_order") or "auto",
            "scale": r.get("scale") if r.get("scale") is not None else 1,
            "offset": r.get("offset") if r.get("offset") is not None else 0,
            "decimals": r.get("decimals") if r.get("decimals") is not None else 2,
            "unit": r.get("unit") or "",
            "length": r.get("length") or 0,
            "writable": bool(r.get("writable")),
            "write_roles": r.get("write_roles") or "",
            "record": bool(r.get("record")),
            "sim": r.get("sim") or "",
            "alarm_enabled": bool(r.get("alarm_enabled")),
            "alarm_hihi": r.get("alarm_hihi"),
            "alarm_high": r.get("alarm_high"),
            "alarm_low": r.get("alarm_low"),
            "alarm_lolo": r.get("alarm_lolo"),
            "alarm_delay": r.get("alarm_delay") or 0,
            "alarm_deadband": r.get("alarm_deadband") or 0,
        })
    return out


def device_snapshot(device_id: int) -> dict:
    dev = db.one("SELECT * FROM devices WHERE id=?", (device_id,))
    if not dev:
        raise ValueError("设备不存在")
    try:
        config = json.loads(dev.get("config") or "{}")
    except json.JSONDecodeError:
        config = {}
    return {
        "driver": dev["driver"],
        "config": config,
        "poll_interval": dev.get("poll_interval") or 1.0,
        "tags": snapshot_tags(device_id, None),
    }


def apply_template(payload: dict, device_id: int | None, name_prefix: str = "",
                   address_from: str = "", address_to: str = "", normalize_address=None) -> dict:
    """把模板里的点位落到一台设备上；地址支持简单前缀替换（例如 40001 → 41001）。"""
    tags = payload.get("tags") or []
    created = skipped = 0
    errors: list[str] = []
    if not device_id:
        raise ValueError("请先选择要导入到哪台设备")
    if not db.one("SELECT id FROM devices WHERE id=?", (device_id,)):
        raise ValueError("设备不存在")
    sort = int((db.one("SELECT COALESCE(MAX(sort),0) AS m FROM tags WHERE device_id=?",
                       (device_id,)) or {}).get("m", 0))
    keys = ["name", "address", "data_type", "word_order", "scale", "offset", "decimals", "unit",
            "length", "writable", "write_roles", "record", "sim", "alarm_enabled", "alarm_hihi",
            "alarm_high", "alarm_low", "alarm_lolo", "alarm_delay", "alarm_deadband"]
    for t in tags:
        tname = str(t.get("name") or "").strip()
        if not tname:
            continue
        address = str(t.get("address") or "").strip()
        if address_from and address.startswith(address_from):
            address = address_to + address[len(address_from):]
        if normalize_address:
            try:
                address = normalize_address(device_id, address)
            except Exception as exc:         # noqa: BLE001
                errors.append(f"{tname}：{getattr(exc, 'detail', str(exc))}")
                continue
        name = (name_prefix or "") + tname
        if db.one("SELECT id FROM tags WHERE device_id=? AND name=?", (device_id, name)):
            skipped += 1
            continue
        sort += 1
        vals = []
        for k in keys:
            if k == "name":
                vals.append(name)
            elif k == "address":
                vals.append(address)
            else:
                v = t.get(k)
                if isinstance(v, bool):
                    v = int(v)
                elif v is None and k in ("alarm_hihi", "alarm_high", "alarm_low", "alarm_lolo"):
                    v = None
                elif v is None:
                    v = 0
                vals.append(v)
        cols = ["device_id"] + keys + ["sort"]
        db.execute(f"INSERT INTO tags({','.join(cols)}) VALUES({','.join(['?'] * len(cols))})",
                   [device_id] + vals + [sort])
        created += 1
    return {"created": created, "skipped": skipped, "errors": errors}


BUILTIN_TEMPLATES = [
    {
        "id": "modbus-meter",
        "name": "Modbus 电力仪表（4 回路）",
        "note": "常见多功能电表：电压 / 电流 / 有功功率 / 电能，40001 起连续寄存器",
        "kind": "tags",
        "payload": {"tags": [
            {"name": "线电压", "address": "40001", "data_type": "float32", "unit": "V", "decimals": 1},
            {"name": "相电流", "address": "40003", "data_type": "float32", "unit": "A", "decimals": 2},
            {"name": "有功功率", "address": "40005", "data_type": "float32", "unit": "kW", "decimals": 2},
            {"name": "功率因数", "address": "40007", "data_type": "float32", "unit": "", "decimals": 3},
            {"name": "累计电能", "address": "40009", "data_type": "float32", "unit": "kWh", "decimals": 1},
        ]},
    },
    {
        "id": "s7-line",
        "name": "S7-200 SMART 产线（V 区）",
        "note": "产量 / 节拍 / 运行状态 / 报警字，地址用 V 区写法，入库自动转 DB1",
        "kind": "tags",
        "payload": {"tags": [
            {"name": "实时产量", "address": "VD100", "data_type": "int32", "unit": "件/h", "decimals": 0},
            {"name": "节拍", "address": "VW110", "data_type": "int16", "unit": "s", "decimals": 1},
            {"name": "运行状态", "address": "V100.0", "data_type": "bool", "unit": "", "decimals": 0},
            {"name": "报警字", "address": "VW120", "data_type": "uint16", "unit": "", "decimals": 0},
        ]},
    },
    {
        "id": "temp-humi",
        "name": "温湿度变送器",
        "note": "机房 / 车间环境监测常用两点",
        "kind": "tags",
        "payload": {"tags": [
            {"name": "环境温度", "address": "40001", "data_type": "int16", "unit": "℃", "decimals": 1,
             "scale": 0.1, "alarm_high": 35, "alarm_low": 5},
            {"name": "环境湿度", "address": "40002", "data_type": "int16", "unit": "%RH", "decimals": 1,
             "scale": 0.1, "alarm_high": 80},
        ]},
    },
]


def list_templates() -> list[dict]:
    rows = db.query("SELECT * FROM tag_templates ORDER BY id DESC")
    out = []
    for r in rows:
        try:
            payload = json.loads(r.get("payload") or "{}")
        except json.JSONDecodeError:
            payload = {}
        out.append({
            "id": r["id"],
            "name": r["name"],
            "kind": r.get("kind") or "tags",
            "note": r.get("note") or "",
            "tags": payload.get("tags") or [],
            "driver": payload.get("driver") or "",
            "config": payload.get("config") or {},
            "poll_interval": payload.get("poll_interval") or 1.0,
            "builtin": False,
            "created_at": r.get("created_at") or 0,
        })
    for t in BUILTIN_TEMPLATES:
        payload = t.get("payload") or {}
        out.append({
            "id": t["id"], "name": t["name"], "kind": t.get("kind") or "tags",
            "note": t.get("note") or "", "tags": payload.get("tags") or [],
            "driver": payload.get("driver") or "", "config": payload.get("config") or {},
            "poll_interval": payload.get("poll_interval") or 1.0,
            "builtin": True, "created_at": 0,
        })
    return out


def save_template(name: str, kind: str, device_id: int | None, note: str = "",
                  tag_ids: list[int] | None = None) -> int:
    name = str(name or "").strip()
    if not name:
        raise ValueError("模板名称必填")
    if kind == "device":
        if not device_id:
            raise ValueError("请选择要存为模板的设备")
        payload = device_snapshot(device_id)
    else:
        payload = {"tags": snapshot_tags(device_id, tag_ids)}
        if not payload["tags"]:
            raise ValueError("没有可保存的点位")
    return db.execute(
        "INSERT INTO tag_templates(name,kind,note,payload,created_at) VALUES(?,?,?,?,?)",
        (name, "device" if kind == "device" else "tags", note or "",
         json.dumps(payload, ensure_ascii=False), int(time.time())),
    )


def delete_template(template_id: int) -> None:
    db.execute("DELETE FROM tag_templates WHERE id=?", (template_id,))
