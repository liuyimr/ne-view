"""建屏向导 + 屏幕规格（Screen Spec）导入。

两个入口共用一套落库逻辑：
1. 向导：选行业模板 → 选数据源设备 → 预览绑定 → 生成整屏；
2. 屏幕规格 JSON：AI 生成或手写的画面描述，校验后落库（不内置任何 API Key）。

规格只描述「长什么样、绑什么点位」，不允许写入任意 SQL/脚本，类型与坐标都有白名单和范围限制。
"""
from __future__ import annotations

import json
import time
from typing import Any

from . import db, templates

SPEC_VERSION = 1
MAX_WIDGETS = 40
MAX_TAGS_PER_WIDGET = 12
DESIGN_W, DESIGN_H = 1920, 1080

WIDGET_TYPES = {
    "kpi", "line", "bar", "pie", "gauge", "table", "control",
    "alarms", "status", "text", "button", "lamp", "faceplate",
}

TAG_FIELDS = ("id", "name", "address", "data_type", "unit", "decimals", "device_id", "writable")


def _tags(device_ids: list[int] | None = None) -> list[dict]:
    rows = db.query("SELECT * FROM tags ORDER BY device_id, sort, id")
    out = []
    for r in rows:
        if device_ids and r["device_id"] not in device_ids:
            continue
        item = {k: r.get(k) for k in TAG_FIELDS}
        item["writable"] = bool(item.get("writable"))
        out.append(item)
    return out


def _tag_brief(tag: dict, dev_names: dict[int, str]) -> dict:
    return {
        "id": tag["id"], "name": tag["name"], "unit": tag.get("unit") or "",
        "address": tag.get("address") or "", "device": dev_names.get(tag["device_id"], ""),
    }


def _devices() -> dict[int, str]:
    return {r["id"]: r["name"] for r in db.query("SELECT id, name FROM devices")}


def _widget_preview(w: dict, tags: list[dict], dev_names: dict[int, str]) -> dict:
    ids = templates.pick_tags(w, tags)
    by_id = {t["id"]: t for t in tags}
    bound = [_tag_brief(by_id[i], dev_names) for i in ids if i in by_id]
    hints = w.get("hints") or []
    missing = max(0, len(hints) - len(bound)) if hints else 0
    binding = "auto" if hints else ("manual" if w["type"] in ("control", "button", "faceplate") else "none")
    return {
        "type": w["type"], "title": w.get("title", ""), "subtitle": w.get("subtitle", ""),
        "px_x": w.get("px_x", 0), "px_y": w.get("px_y", 0),
        "px_w": w.get("px_w", 300), "px_h": w.get("px_h", 160),
        "options": w.get("options") or {},
        "bound": bound, "missing": missing, "binding": binding,
    }


def preview(template_id: str, device_ids: list[int] | None = None) -> dict:
    tpl = templates.get(template_id)
    if not tpl:
        raise ValueError("模板不存在")
    tags = _tags(device_ids)
    dev_names = _devices()
    widgets = [_widget_preview(w, tags, dev_names) for w in tpl["widgets"]]
    bound = sum(1 for w in widgets if w["bound"])
    auto = sum(1 for w in widgets if w["binding"] == "auto")
    auto_bound = sum(1 for w in widgets if w["binding"] == "auto" and w["bound"])
    manual = sum(1 for w in widgets if w["binding"] == "manual")
    no_binding = sum(1 for w in widgets if w["binding"] == "none")
    used = {t["id"] for w in widgets for t in w["bound"]}
    warnings: list[str] = []
    if not tags:
        warnings.append("所选设备下没有点位，整屏会生成但全部为空，生成后到「点位管理」补点位再绑定。")
    elif auto and auto_bound == 0:
        warnings.append("没有自动组件匹配到点位：检查点位名称是否包含 压力/流量/温度/电流 等关键词，或单位是否一致。")
    return {
        "template": {
            "id": tpl["id"], "name": tpl["name"], "title": tpl.get("title", ""),
            "subtitle": tpl.get("subtitle", ""), "desc": tpl.get("desc", ""),
        },
        "screen": {"name": tpl["name"], "title": tpl.get("title") or tpl["name"],
                   "subtitle": tpl.get("subtitle") or ""},
        "widgets": widgets,
        "stats": {"widgets": len(widgets), "bound": bound, "auto": auto, "auto_bound": auto_bound,
                  "missing": auto - auto_bound, "manual": manual, "no_binding": no_binding,
                  "tags_used": len(used), "tags_available": len(tags)},
        "warnings": warnings,
    }


def _next_screen_id() -> tuple[int, int]:
    max_id = int((db.one("SELECT COALESCE(MAX(id),0) AS m FROM screens") or {}).get("m", 0))
    max_sort = int((db.one("SELECT COALESCE(MAX(sort),0) AS m FROM screens") or {}).get("m", 0))
    return max_id + 1, max_sort + 1


def _insert_screen(name: str, title: str, subtitle: str) -> int:
    sid, sort = _next_screen_id()
    db.execute(
        "INSERT INTO screens(id,name,title,subtitle,options,sort) VALUES(?,?,?,?,?,?)",
        (sid, name, title, subtitle,
         json.dumps({"rotate": 0, "cols": 12, "rows": 8}, ensure_ascii=False), sort),
    )
    return sid


def _insert_widget(sid: int, sort: int, w: dict, tag_ids: list[int]) -> None:
    db.execute(
        "INSERT INTO widgets(screen_id,type,title,subtitle,tags,options,x,y,w,h,"
        "px_x,px_y,px_w,px_h,z,locked,hidden,group_id,sort)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sid, w.get("type", "kpi"), w.get("title", ""), w.get("subtitle", ""),
         json.dumps(tag_ids), json.dumps(w.get("options") or {}, ensure_ascii=False),
         0, 0, 1, 1,
         int(w.get("px_x", 0)), int(w.get("px_y", 0)),
         int(w.get("px_w", 300)), int(w.get("px_h", 160)), 0, 0, 0, "", sort),
    )


def create_from_template(template_id: str, device_ids: list[int] | None, name: str, title: str,
                         subtitle: str, username: str) -> dict:
    data = preview(template_id, device_ids)
    tags = _tags(device_ids)
    sid = _insert_screen(name or data["screen"]["name"], title or data["screen"]["title"],
                         subtitle if subtitle is not None else data["screen"]["subtitle"])
    tpl = templates.get(template_id)
    bound_total = 0
    for sort, w in enumerate(tpl["widgets"]):
        ids = templates.pick_tags(w, tags)
        if ids:
            bound_total += 1
        _insert_widget(sid, sort, w, ids)
    db.oplog(kind="config", username=username, ok=True,
             message=f"向导建屏 {sid}（模板 {template_id}，绑定 {bound_total}/{len(tpl['widgets'])} 个组件）")
    return {"id": sid, "bound": bound_total, "total": len(tpl["widgets"]), "warnings": data["warnings"]}


# ------------------------------------------------------------------ 屏幕规格 JSON
def _clamp(v: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _resolve_tags(refs: Any, tags: list[dict]) -> tuple[list[int], list[str]]:
    """把 ["出口压力", 12, {"name": "..."}, {"address": "40001"}] 解析成点位 ID。"""
    if refs is None:
        return [], []
    if not isinstance(refs, list):
        refs = [refs]
    out: list[int] = []
    warns: list[str] = []
    by_id = {t["id"]: t for t in tags}
    for ref in refs[:MAX_TAGS_PER_WIDGET]:
        hit = None
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            hit = by_id.get(int(ref))
        elif isinstance(ref, str):
            exact = [t for t in tags if t["name"] == ref]
            hit = exact[0] if exact else None
            if not hit:
                low = ref.lower()
                hit = next((t for t in tags if low and low in str(t["name"]).lower()), None)
        elif isinstance(ref, dict):
            tid = ref.get("id") or ref.get("tag_id")
            if tid is not None:
                try:
                    hit = by_id.get(int(tid))
                except (TypeError, ValueError):
                    hit = None
            if not hit and ref.get("name"):
                hit = next((t for t in tags if t["name"] == ref["name"]), None)
            if not hit and ref.get("address"):
                hit = next((t for t in tags if str(t["address"]) == str(ref["address"])), None)
        if hit and hit["id"] not in out:
            out.append(hit["id"])
        elif not hit:
            warns.append(f"点位「{ref}」没找到，已留空")
    return out, warns


FACEPLATE_SLOTS = (
    # key, 名称关键词, 是否要求可写
    ("run", ("运行",), False),
    ("fault", ("故障", "报警"), False),
    ("start", ("启动", "运行使能", "使能"), True),
    ("stop", ("停止", "停机"), True),
    ("reset", ("复位", "清除"), True),
    ("mode", ("手自动", "自动", "模式"), False),
)


def _auto_faceplate(options: dict, tag_ids: list[int], tags: list[dict]) -> tuple[dict, str]:
    """设备面板按槽位取点位；规格里只给了 tags 时，按点位名做一次保守的自动匹配。"""
    opts = dict(options)
    slots = opts.get("slots") if isinstance(opts.get("slots"), dict) else {}
    slots = {k: v for k, v in slots.items() if v}
    picked = []
    for key, words, need_write in FACEPLATE_SLOTS:
        if slots.get(key):
            continue
        for t in tags:
            if t["id"] not in tag_ids or bool(t.get("writable")) != need_write:
                continue
            if any(w in str(t.get("name") or "") for w in words):
                slots[key] = str(t["id"])
                picked.append(key)
                break
    opts["slots"] = slots
    if not slots:
        return opts, "设备面板需要在编辑器里指定运行/故障/启停点位（槽位），只写 tags 不会自动生效"
    if picked:
        names = "、".join({"run": "运行", "fault": "故障", "start": "启动",
                           "stop": "停止", "reset": "复位", "mode": "手/自动"}[k] for k in picked)
        return opts, f"设备面板的 {names} 槽位是按点位名自动匹配的，请到编辑器确认"
    return opts, ""


def normalize_spec(spec: dict, device_ids: list[int] | None = None) -> dict:
    """校验并归一化屏幕规格，返回 {screen, widgets:[{...,tag_ids}], warnings}。"""
    if not isinstance(spec, dict):
        raise ValueError("规格必须是一个 JSON 对象")
    version = spec.get("version", SPEC_VERSION)
    if int(version or 0) > SPEC_VERSION:
        raise ValueError(f"规格版本 {version} 高于当前支持的 {SPEC_VERSION}，请升级 NE-View")
    raw_widgets = spec.get("widgets")
    if not isinstance(raw_widgets, list) or not raw_widgets:
        raise ValueError("widgets 不能为空，至少给一个组件")
    if len(raw_widgets) > MAX_WIDGETS:
        raise ValueError(f"组件太多（{len(raw_widgets)}），一次最多 {MAX_WIDGETS} 个")
    tags = _tags(device_ids)
    warnings: list[str] = []
    widgets: list[dict] = []
    for i, raw in enumerate(raw_widgets):
        if not isinstance(raw, dict):
            warnings.append(f"第 {i + 1} 个组件不是对象，已跳过")
            continue
        typ = str(raw.get("type") or "").strip()
        if typ not in WIDGET_TYPES:
            warnings.append(f"第 {i + 1} 个组件类型「{typ}」不支持，已跳过")
            continue
        px_x = _clamp(raw.get("px_x", raw.get("x")), 0, DESIGN_W - 80, 20)
        px_y = _clamp(raw.get("px_y", raw.get("y")), 0, DESIGN_H - 60, 100)
        px_w = _clamp(raw.get("px_w", raw.get("w")), 60, DESIGN_W - px_x, 320)
        px_h = _clamp(raw.get("px_h", raw.get("h")), 50, DESIGN_H - px_y, 160)
        options = raw.get("options") if isinstance(raw.get("options"), dict) else {}
        tag_ids, tw = _resolve_tags(raw.get("tags", raw.get("tag_ids")), tags)
        warnings.extend(f"{raw.get('title') or typ}：{m}" for m in tw)
        if typ == "faceplate":
            options, fw = _auto_faceplate(options, tag_ids, tags)
            if fw:
                warnings.append(f"{raw.get('title') or '设备面板'}：{fw}")
        widgets.append({
            "type": typ, "title": str(raw.get("title") or "")[:80],
            "subtitle": str(raw.get("subtitle") or "")[:120],
            "px_x": px_x, "px_y": px_y, "px_w": px_w, "px_h": px_h,
            "options": options, "tag_ids": tag_ids,
        })
    if not widgets:
        raise ValueError("没有可用的组件（类型都不在支持列表里）")
    screen = {
        "name": str(spec.get("name") or "AI 建屏")[:60],
        "title": str(spec.get("title") or "NE 数据大屏")[:80],
        "subtitle": str(spec.get("subtitle") or "")[:120],
    }
    return {"screen": screen, "widgets": widgets, "warnings": warnings}


def create_from_spec(spec: dict, username: str, device_ids: list[int] | None = None) -> dict:
    data = normalize_spec(spec, device_ids)
    sid = _insert_screen(data["screen"]["name"], data["screen"]["title"], data["screen"]["subtitle"])
    for sort, w in enumerate(data["widgets"]):
        _insert_widget(sid, sort, w, w["tag_ids"])
    bound = sum(1 for w in data["widgets"] if w["tag_ids"])
    db.oplog(kind="config", username=username, ok=True,
             message=f"按屏幕规格建屏 {sid}（{len(data['widgets'])} 个组件，绑定 {bound} 个）")
    return {"id": sid, "widgets": len(data["widgets"]), "bound": bound,
            "warnings": data["warnings"], "screen": data["screen"]}


# ------------------------------------------------------------------ AI 提示词（不带 Key）
AI_PROMPT_RULES = """你是工业数据大屏组态助手。只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
画布固定 1920×1080，顶部 92px 是标题栏，组件不要压到 y<100 的区域。

JSON 结构：
{
  "version": 1,
  "name": "屏幕名称（中文，短）",
  "title": "大屏大标题",
  "subtitle": "英文副标题",
  "widgets": [
    {
      "type": "kpi|line|bar|pie|gauge|table|control|alarms|status|text|button|lamp|faceplate",
      "title": "组件标题",
      "subtitle": "小字说明",
      "px_x": 20, "px_y": 104, "px_w": 455, "px_h": 150,
      "tags": ["点位名称或点位 ID，可多个"],
      "options": {"unit": "MPa", "decimals": 2, "color": "#22d3ee"}
    }
  ]
}

规则：
- 布局从 0..1920 / 100..1080，组件之间不要重叠，kpi 一行 4 个时宽约 455、高 150；
- tags 只能从下面「可用点位」里选，写点位 ID 最稳；没有合适点位就留空数组；
- 控制类（control/button/faceplate）只绑定「允许写入」的点位；
- 表格/趋势/占比最多 6 个点位，别把几十个点位塞进一个组件；
- 组件总数不超过 20 个，优先 KPI 4 个 + 趋势 1 个 + 仪表 1 个 + 表格 1 个 + 报警 1 个 + 控制 1 个。"""


def ai_prompt(device_ids: list[int] | None = None, scene: str = "") -> dict:
    tags = _tags(device_ids)
    dev_names = _devices()
    lines = []
    for t in tags[:120]:
        lines.append(f"- id={t['id']} 名称={t['name']} 地址={t['address']} 单位={t['unit'] or '无'} "
                     f"类型={t['data_type']} {'可写' if t['writable'] else '只读'} 设备={dev_names.get(t['device_id'], '')}")
    body = "\n".join(lines) or "（当前没有点位，先给一套只含 text/alarms/status 的骨架）"
    scene_line = f"\n场景要求：{scene.strip()}\n" if scene.strip() else ""
    prompt = f"{AI_PROMPT_RULES}\n{scene_line}\n可用点位（共 {len(tags)} 个，最多列 120 个）：\n{body}\n\n请直接输出 JSON。"
    return {"prompt": prompt, "tags": len(tags), "generated_at": int(time.time())}