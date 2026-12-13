"""驱动基类与数据解码工具。新增设备类型只需实现本类并注册。"""
from __future__ import annotations

import struct
from typing import Any


class DriverError(Exception):
    """连接或通讯失败（会触发重连与设备离线标记）。"""


class TagError(Exception):
    """单个点位读写失败（只把该点标记为坏质量）。"""


# 数据类型 -> (字节数, struct 格式)
TYPES: dict[str, tuple[int, str]] = {
    "bool": (2, ">H"),
    "int8": (1, ">b"),
    "uint8": (1, ">B"),
    "int16": (2, ">h"),
    "uint16": (2, ">H"),
    "int32": (4, ">i"),
    "uint32": (4, ">I"),
    "int64": (8, ">q"),
    "uint64": (8, ">Q"),
    "float32": (4, ">f"),
    "float64": (8, ">d"),
    "string": (2, ">H"),
}

TYPE_OPTIONS = [
    {"value": "auto", "label": "自动（按地址判断）"},
    {"value": "bool", "label": "布尔 BOOL"},
    {"value": "int16", "label": "16 位有符号 INT"},
    {"value": "uint16", "label": "16 位无符号 UINT/WORD"},
    {"value": "int32", "label": "32 位有符号 DINT"},
    {"value": "uint32", "label": "32 位无符号 UDINT/DWORD"},
    {"value": "int64", "label": "64 位有符号 LINT"},
    {"value": "uint64", "label": "64 位无符号 ULINT"},
    {"value": "float32", "label": "32 位浮点 REAL"},
    {"value": "float64", "label": "64 位浮点 LREAL"},
    {"value": "string", "label": "字符串 STRING"},
]


def byte_size(data_type: str, length: int = 0) -> int:
    if data_type == "string":
        return max(2, length or 16)
    return TYPES.get(data_type, (2, ">H"))[0]


def word_count(data_type: str, length: int = 0) -> int:
    """所需 16 位寄存器/字数。"""
    size = byte_size(data_type, length)
    return max(1, (size + 1) // 2)


def decode_bytes(raw: bytes, data_type: str, word_order: str = "big") -> Any:
    data_type = data_type if data_type in TYPES else "uint16"
    raw = bytes(raw)
    if data_type == "string":
        return raw.split(b"\x00")[0].decode("ascii", errors="ignore").strip()
    if data_type == "bool":
        return any(raw)
    size, fmt = TYPES[data_type]
    raw = raw[-size:] if len(raw) > size else raw.ljust(size, b"\x00")
    if word_order == "little" and size > 2:
        words = [raw[i:i + 2] for i in range(0, size, 2)]
        raw = b"".join(reversed(words))
    try:
        return struct.unpack(fmt, raw)[0]
    except struct.error as exc:              # pragma: no cover
        raise TagError(f"解码失败：{exc}") from exc


def encode_bytes(value: Any, data_type: str, word_order: str = "big", length: int = 0) -> bytes:
    data_type = data_type if data_type in TYPES else "uint16"
    if data_type == "string":
        size = max(2, length or 16)
        raw = str(value).encode("ascii", errors="ignore")[:size].ljust(size, b"\x00")
        return raw
    if data_type == "bool":
        return struct.pack(">H", 1 if value else 0)
    size, fmt = TYPES[data_type]
    if data_type in ("float32", "float64"):
        packed = struct.pack(fmt, float(value))
    else:
        packed = struct.pack(fmt, int(round(float(value))))
    if word_order == "little" and size > 2:
        words = [packed[i:i + 2] for i in range(0, size, 2)]
        packed = b"".join(reversed(words))
    return packed


class BaseDriver:
    key: str = ""
    name: str = ""
    desc: str = ""
    fields: list[dict] = []          # 连接参数表单描述，供后台自动生成
    address_hint: str = ""           # 一行提示，显示在输入框下方
    # 地址帮助：后台「?」弹窗按顺序渲染，value 可点击直接填入
    addr_help: list[dict] = []       # [{"value": "40001", "label": "保持寄存器", "note": "可读写，最常用"}]
    addr_tips: list[str] = []        # 现场常见坑，逐条列出

    def __init__(self, config: dict | None):
        self.cfg = config or {}

    # 生命周期 ------------------------------------------------------
    def connect(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass

    # 读写 ----------------------------------------------------------
    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        raise NotImplementedError

    def write_tag(self, tag: dict, value: Any) -> None:
        raise DriverError("该驱动不支持写入")

    # 工具 ----------------------------------------------------------
    def _num(self, key: str, default, cast=float):
        try:
            raw = self.cfg.get(key, default)
            if raw in (None, ""):
                return default
            return cast(raw)
        except (TypeError, ValueError):
            return default

    def _scale(self, tag: dict, raw: Any) -> Any:
        if isinstance(raw, str) or raw is None:
            return raw
        if isinstance(raw, bool):
            return raw
        try:
            value = float(raw) * float(tag.get("scale", 1) or 1) + float(tag.get("offset", 0) or 0)
        except (TypeError, ValueError):
            return raw
        decimals = int(tag.get("decimals", 2) or 0)
        return round(value, max(0, min(decimals, 8)))