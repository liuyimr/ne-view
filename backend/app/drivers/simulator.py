"""模拟驱动：没有现场设备时也能把大屏跑起来，便于演示与调试。

点位地址写成表达式即可：
  sine(68,14,120)   中心 68、振幅 14、周期 120 秒
  random(0,100)     随机数
  bool(0.85)        85% 概率为真
  count(820,0.6)    从 820 起每秒递增 0.6
  walk(50,20,1)     随机游走
  const(42)         固定值
"""
from __future__ import annotations

import math
import random
import re
import time
from typing import Any

from .base import BaseDriver, TagError

_RE = re.compile(r"^\s*([a-zA-Z]+)\s*\((.*)\)\s*$")

# 写入值放在模块级：写值走的是独立短连接（另一个驱动实例），需要与采集线程共享
WRITTEN: dict[int, Any] = {}


def parse_spec(text: str) -> tuple[str, list[float]]:
    """严格解析模拟表达式，禁止把 40001 等错地址静默当成随机数。"""
    m = _RE.match(str(text or ""))
    if not m:
        raise ValueError("模拟地址必须是 sine()/random()/bool()/count()/walk()/const() 表达式")
    kind = m.group(1).lower()
    if kind not in ("sine", "random", "bool", "count", "walk", "const"):
        raise ValueError(f"不支持的模拟函数 {kind}()；可用 sine/random/bool/count/walk/const")
    try:
        args = [float(x) for x in m.group(2).split(",") if x.strip() != ""]
    except ValueError as exc:
        raise ValueError("模拟表达式参数必须是数字，例如 random(0,100)") from exc
    return kind, args


class SimulatorDriver(BaseDriver):
    key = "simulator"
    name = "模拟设备"
    desc = "不接硬件也能出数据，用于演示、调试大屏和联调报警逻辑"
    address_hint = "sine(68,14,120) / random(0,100) / bool(0.85) / count(820,0.6) / const(1)"
    addr_help = [
        {"value": "sine(68,14,120)", "label": "正弦波动", "note": "中心 68、振幅 14、周期 120 秒，适合温度/压力"},
        {"value": "random(0,100)", "label": "随机数", "note": "在区间内随机，适合流量、噪声类数据"},
        {"value": "count(820,0.6)", "label": "累加计数", "note": "从 820 起每秒增加 0.6，适合产量计数"},
        {"value": "bool(0.85)", "label": "随机布尔", "note": "85% 概率为 1，适合运行状态、报警位"},
        {"value": "walk(50,20,1)", "label": "随机游走", "note": "从 50 起、步长 20 上下浮动"},
        {"value": "const(42)", "label": "固定值", "note": "恒定输出，适合设定值"},
    ]
    addr_tips = [
        "模拟设备的地址填表达式就行，不需要真实寄存器，用来在没接 PLC 时把大屏先跑起来。",
        "把真机接好之后，把设备的驱动改成对应协议、再把点位地址换成真实地址即可，大屏和组件不用动。",
        "写过值的模拟点位会保持写入值，重启服务后恢复表达式输出。",
    ]
    fields = []

    def __init__(self, config: dict | None):
        super().__init__(config)
        self.t0 = time.time()
        self.walk: dict[int, float] = {}
        self.rnd = random.Random()
        self.overrides = WRITTEN                   # 写值后保持住，便于演示“下发→回读”

    def connect(self) -> None:
        self.t0 = time.time()

    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        now = time.time() - self.t0
        out: dict[int, Any] = {}
        for tag in tags:
            key = tag["id"]
            if key in self.overrides:            # 写入值已是工程值，回读时不能再次缩放
                out[key] = self._norm(tag, self.overrides[key])
                continue
            spec = tag.get("sim") or tag.get("address") or ""
            try:
                kind, args = parse_spec(spec)
            except ValueError as exc:
                raise TagError(f"点位「{tag.get('name') or key}」模拟地址错误：{exc}") from exc
            if kind == "sine":
                center = args[0] if len(args) > 0 else 50
                amp = args[1] if len(args) > 1 else 10
                period = args[2] if len(args) > 2 else 60
                phase = (key * 37) % 360
                value = center + amp * math.sin(2 * math.pi * now / max(1e-6, period) + math.radians(phase))
            elif kind == "bool":
                p = args[0] if args else 0.5
                value = self.rnd.random() < p
            elif kind == "count":
                start = args[0] if args else 0
                rate = args[1] if len(args) > 1 else 1
                value = start + rate * now
            elif kind == "walk":
                center = args[0] if args else 50
                amp = args[1] if len(args) > 1 else 20
                step = args[2] if len(args) > 2 else 1
                cur = self.walk.get(key, center)
                cur += self.rnd.uniform(-step, step)
                cur = min(center + amp, max(center - amp, cur))
                self.walk[key] = cur
                value = cur
            elif kind == "const":
                value = args[0] if args else 0
            else:
                lo = args[0] if len(args) > 0 else 0
                hi = args[1] if len(args) > 1 else 100
                value = self.rnd.uniform(lo, hi)
            out[key] = self._norm(tag, self._scale(tag, value))
        return out

    @staticmethod
    def _norm(tag: dict, value: Any) -> Any:
        """bool 点位统一成 True/False：const(1)、sine 之类写法的数值也按真假转。"""
        dt = (tag.get("data_type") or "").lower()
        if dt != "bool":
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "on", "yes", "是", "开")
        return bool(value)

    def write_tag(self, tag: dict, value: Any) -> None:
        """模拟器：写入值直接成为该点位的回读值，便于验证“下发 → 回读”整条链路。"""
        value = self._norm(tag, True if value in (1, "1", True, "true", "on") else
                           (False if value in (0, "0", False, "false", "off") else value))
        self.overrides[tag["id"]] = value
        self._last_write = (tag["id"], value)