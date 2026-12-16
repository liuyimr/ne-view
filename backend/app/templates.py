"""行业模板：一套开箱即用的画面骨架，按「单位 + 名称关键词」自动匹配已有点位。

设计取舍：
- 模板只存画面结构和「点位线索」（hints），不存具体点位 ID；
- 建屏时按线索在现有点位里挑最像的，挑不到就留空，用户再拖一次点位即可；
- 这样同一套模板可以复用到不同现场，也不会把别人的点位名硬编码进来。
"""
from __future__ import annotations

from typing import Any

# 画布 1920×1080，顶部 92px 留给标题
KPI_Y, KPI_H = 104, 150
MID_Y, MID_H = 274, 330
BOT_Y, BOT_H = 624, 250


def _kpi(title: str, sub: str, hint: dict, unit: str, color: str, decimals: int, x: int) -> dict:
    return {
        "type": "kpi", "title": title, "subtitle": sub,
        "px_x": x, "px_y": KPI_Y, "px_w": 455, "px_h": KPI_H,
        "options": {"unit": unit, "color": color, "decimals": decimals},
        "hints": [hint],
    }


def _panel(typ: str, title: str, sub: str, x: int, y: int, w: int, h: int,
           hints: list[dict] | None = None, options: dict | None = None) -> dict:
    return {
        "type": typ, "title": title, "subtitle": sub,
        "px_x": x, "px_y": y, "px_w": w, "px_h": h,
        "options": options or {}, "hints": hints or [],
    }


_LINK = {"type": "status", "title": "采集链路", "subtitle": "设备在线状态",
         "px_x": 20, "px_y": 894, "px_w": 1880, "px_h": 150, "options": {}}


TEMPLATES: list[dict] = [
    {
        "id": "pump",
        "name": "泵站 / 水处理",
        "title": "泵站运行监控",
        "subtitle": "PUMP STATION MONITORING",
        "desc": "四路关键参数 + 压力趋势 + 变频频率 + 泵组控制，适合供水泵房、污水提升站",
        "scene": ["出口压力", "流量", "液位", "变频"],
        "widgets": [
            _kpi("出口压力", "母管", {"kw": ["压力"], "unit": "MPa"}, "MPa", "#22d3ee", 2, 20),
            _kpi("瞬时流量", "出水", {"kw": ["流量"], "unit": "m³/h"}, "m³/h", "#3b82f6", 1, 495),
            _kpi("集水池液位", "当前", {"kw": ["液位", "水位"], "unit": "m"}, "m", "#34d399", 2, 970),
            _kpi("今日累计", "出水量", {"kw": ["累计", "总量"], "unit": "m³"}, "m³", "#f59e0b", 0, 1445),
            _panel("line", "出口压力趋势", "最近 5 分钟", 20, MID_Y, 780, MID_H,
                   [{"kw": ["压力"], "unit": "MPa"}]),
            _panel("gauge", "变频器频率", "1# 泵", 820, MID_Y, 350, MID_H,
                   [{"kw": ["频率"], "unit": "Hz"}],
                   {"min": 0, "max": 50, "unit": "Hz"}),
            _panel("pie", "各泵流量占比", "实时", 1180, MID_Y, 270, MID_H,
                   [{"kw": ["流量"]}]),
            _panel("table", "实时数据总览", "全部点位", 1465, MID_Y, 435, MID_H,
                   [{"kw": ["压力"]}, {"kw": ["流量"]}, {"kw": ["液位"]}, {"kw": ["电流"]}]),
            _panel("control", "泵组控制", "登录后可下发", 20, BOT_Y, 620, BOT_H),
            _panel("alarms", "实时报警", "按等级排序", 660, BOT_Y, 600, BOT_H),
            _panel("bar", "各泵电流对比", "实时 A", 1280, BOT_Y, 620, BOT_H,
                   [{"kw": ["电流"], "unit": "A"}], {"unit": "A"}),
            dict(_LINK),
        ],
    },
    {
        "id": "air",
        "name": "空压站",
        "title": "空压站运行监控",
        "subtitle": "AIR COMPRESSOR STATION",
        "desc": "排气压力/温度 + 机组功率 + 负载仪表 + 机组启停控制，适合空压机房、气源站",
        "scene": ["排气压力", "排气温度", "机组功率", "启停"],
        "widgets": [
            _kpi("排气压力", "总管", {"kw": ["压力"], "unit": "MPa"}, "MPa", "#22d3ee", 2, 20),
            _kpi("排气温度", "1# 机组", {"kw": ["温度"], "unit": "℃"}, "℃", "#f43f5e", 1, 495),
            _kpi("机组功率", "实时", {"kw": ["功率"], "unit": "kW"}, "kW", "#3b82f6", 1, 970),
            _kpi("累计运行", "小时", {"kw": ["累计", "运行"], "unit": "h"}, "h", "#a78bfa", 1, 1445),
            _panel("line", "排气压力趋势", "最近 5 分钟", 20, MID_Y, 780, MID_H,
                   [{"kw": ["压力"], "unit": "MPa"}]),
            _panel("gauge", "机组负载率", "1# 机组", 820, MID_Y, 350, MID_H,
                   [{"kw": ["负载", "负荷"], "unit": "%"}], {"min": 0, "max": 100, "unit": "%"}),
            _panel("pie", "功率分布", "实时 kW", 1180, MID_Y, 270, MID_H,
                   [{"kw": ["功率"], "unit": "kW"}], {"unit": "kW"}),
            _panel("table", "实时数据总览", "全部点位", 1465, MID_Y, 435, MID_H,
                   [{"kw": ["压力"]}, {"kw": ["温度"]}, {"kw": ["功率"]}]),
            _panel("control", "机组启停", "登录后可下发", 20, BOT_Y, 620, BOT_H),
            _panel("alarms", "实时报警", "按等级排序", 660, BOT_Y, 600, BOT_H),
            _panel("bar", "各机组功率对比", "实时 kW", 1280, BOT_Y, 620, BOT_H,
                   [{"kw": ["功率"], "unit": "kW"}], {"unit": "kW"}),
            dict(_LINK),
        ],
    },
    {
        "id": "power",
        "name": "配电与能耗",
        "title": "配电与能耗监测",
        "subtitle": "POWER & ENERGY MONITORING",
        "desc": "电压/电流/功率/电量 + 功率趋势 + 分项能耗，适合配电房、车间能耗看板",
        "scene": ["电压", "电流", "有功功率", "电量"],
        "widgets": [
            _kpi("有功功率", "全站", {"kw": ["有功", "功率"], "unit": "kW"}, "kW", "#f59e0b", 1, 20),
            _kpi("线电压", "A-B", {"kw": ["电压"], "unit": "V"}, "V", "#22d3ee", 1, 495),
            _kpi("相电流", "A 相", {"kw": ["电流"], "unit": "A"}, "A", "#3b82f6", 1, 970),
            _kpi("今日电量", "累计", {"kw": ["电量", "电度", "kWh"], "unit": "kWh"}, "kWh", "#34d399", 1, 1445),
            _panel("line", "有功功率趋势", "最近 5 分钟", 20, MID_Y, 780, MID_H,
                   [{"kw": ["有功", "功率"], "unit": "kW"}], {"unit": "kW"}),
            _panel("gauge", "功率因数", "全站", 820, MID_Y, 350, MID_H,
                   [{"kw": ["因数", "功率因数"]}], {"min": 0, "max": 1, "unit": ""}),
            _panel("pie", "分项能耗占比", "实时 kW", 1180, MID_Y, 270, MID_H,
                   [{"kw": ["功率"], "unit": "kW"}], {"unit": "kW"}),
            _panel("table", "实时电参量", "全部点位", 1465, MID_Y, 435, MID_H,
                   [{"kw": ["电压"]}, {"kw": ["电流"]}, {"kw": ["功率"]}, {"kw": ["电量"]}]),
            _panel("bar", "各回路功率对比", "实时 kW", 20, BOT_Y, 800, BOT_H,
                   [{"kw": ["功率"], "unit": "kW"}], {"unit": "kW"}),
            _panel("alarms", "实时报警", "按等级排序", 840, BOT_Y, 620, BOT_H),
            _panel("control", "回路控制", "登录后可下发", 1480, BOT_Y, 420, BOT_H),
            dict(_LINK),
        ],
    },
]


def catalog() -> list[dict]:
    return [
        {
            "id": t["id"], "name": t["name"], "title": t["title"], "subtitle": t["subtitle"],
            "desc": t["desc"], "scene": t["scene"], "widgets": len(t["widgets"]),
        }
        for t in TEMPLATES
    ]


def get(key: str) -> dict | None:
    for t in TEMPLATES:
        if t["id"] == key:
            return t
    return None


def _score(hint: dict, tag: dict) -> int:
    """线索打分：单位一致 +2，命中一个关键词 +1；0 分表示不匹配。"""
    score = 0
    unit = (hint.get("unit") or "").strip().lower()
    tag_unit = (tag.get("unit") or "").strip().lower()
    if unit and tag_unit and unit == tag_unit:
        score += 3
    name = (tag.get("name") or "").lower()
    for kw in hint.get("kw") or []:
        if kw and kw.lower() in name:
            score += 1
    return score


def pick_tags(widget: dict, tags: list[dict]) -> list[int]:
    """给一个模板组件挑点位：按 hints 顺序各挑一个最像的，已选中的不重复用。"""
    picked: list[int] = []
    for hint in widget.get("hints") or []:
        best, best_score = None, 0
        for tag in tags:
            if tag["id"] in picked:
                continue
            score = _score(hint, tag)
            if score > best_score:
                best, best_score = tag, score
        if best is not None and best_score > 0:
            picked.append(best["id"])
        if len(picked) >= 8:
            break
    return picked