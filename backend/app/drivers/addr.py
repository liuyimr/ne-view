"""点位地址解析。三类设备各有一套寻址习惯，这里统一做规范化。"""
from __future__ import annotations

import re


class AddressError(ValueError):
    pass


# ------------------------------------------------------------------ Modbus
# 支持两种写法：
#   1) 传统 5 位编号：00001 线圈 / 10001 离散输入 / 30001 输入寄存器 / 40001 保持寄存器
#   2) 前缀写法：C0 线圈 / DI0 离散输入 / IR0 输入寄存器 / HR0 保持寄存器（均为 0 基）
#   3) 纯数字（1~4 位）视为 0 基保持寄存器地址
_PREFIX = {
    "HR": 3, "HOLDING": 3, "H": 3,
    "IR": 4, "INPUT": 4, "I": 4,
    "C": 1, "COIL": 1, "CO": 1,
    "DI": 2, "DISCRETE": 2, "DISC": 2,
}
_RE_PREFIX = re.compile(r"^([A-Z]+)\s*:?\s*(\d+)$")


def parse_modbus(raw: str) -> tuple[int, int]:
    s = str(raw or "").strip().upper().replace(" ", "").replace("\t", "")
    if not s:
        raise AddressError("Modbus 地址为空")
    m = _RE_PREFIX.match(s)
    if m and m.group(1) in _PREFIX:
        return _PREFIX[m.group(1)], int(m.group(2))
    if s.isdigit():
        n = int(s)
        if len(s) == 5:
            head = s[0]
            if head == "0":
                return 1, max(0, n - 1)
            if head == "1":
                return 2, n - 10001
            if head == "3":
                return 4, n - 30001
            if head == "4":
                return 3, n - 40001
        return 3, n
    raise AddressError(f"无法识别的 Modbus 地址：{raw}（示例：40001 / HR0 / IR10 / C0）")


# ------------------------------------------------------------------ 西门子 S7
# 支持：DB1.DBD0、DB1.DBW2、DB1.DBB4、DB1.DBX6.1、M10.0、MB10、MW12、MD14、
#       I0.0 / E0.0、Q0.0 / A0.0、PE/PI、PA/PQ
#       S7-200 SMART 的 V 区（VB/VW/VD/V100.3），V 区在 S7 协议里就是 DB1
_AREA_ALIAS = {
    "M": "MK", "MB": "MK", "MW": "MK", "MD": "MK", "MKW": "MK", "MKD": "MK",
    "I": "PE", "E": "PE", "IB": "PE", "EW": "PE", "ID": "PE", "PI": "PE",
    "Q": "PA", "A": "PA", "QB": "PA", "QW": "PA", "QD": "PA", "PQ": "PA",
}

_RE_DB = re.compile(r"^DB(\d+)\.(DBX|DBB|DBW|DBD)?(\d+)(?:\.([0-7]))?$")
_RE_M = re.compile(r"^(M|MB|MW|MD|I|IB|IW|ID|E|EB|EW|ED|Q|QB|QW|QD|A|AB|AW|AD|PI|PQ)(\d+)(?:\.([0-7]))?$")
_RE_V = re.compile(r"^V([BWD])?(\d+)(?:\.([0-7]))?$")


def siemens_v_alias(raw: str) -> str:
    """把 S7-200 SMART 的 V 区写法展开成 DB1 写法，不是 V 写法时原样返回。

    V 区在 S7 协议里就是 DB1：VB100→DB1.DBB100、VW100→DB1.DBW100、
    VD100→DB1.DBD100、V100.3→DB1.DBX100.3，只写 V100 按字节处理。
    """
    s = str(raw or "").strip().upper().replace(" ", "")
    m = _RE_V.match(s)
    if not m:
        return s
    kind, num, bit = m.group(1), m.group(2), m.group(3)
    if bit is not None:
        if kind in ("W", "D"):
            raise AddressError(f"{raw} 不是合法地址：位号只能跟在字节地址后面，例如 V100.3")
        return f"DB1.DBX{num}.{bit}"
    return f"DB1.DB{kind or 'B'}{num}"


def normalize_siemens(raw: str) -> str:
    """入库前的规范化：V 区别名统一存成 DB1.*，其余地址只做去空格/大写。"""
    try:
        return siemens_v_alias(raw)
    except AddressError:
        return str(raw or "").strip()


def parse_siemens(raw: str) -> dict:
    """返回 {area, db, start, bit, width_hint}；width_hint 为地址自带位宽（位）。"""
    s = siemens_v_alias(raw)
    if not s:
        raise AddressError("S7 地址为空")
    m = _RE_DB.match(s)
    if m:
        db, kind, num, bit = int(m.group(1)), m.group(2) or "DBX", int(m.group(3)), m.group(4)
        width = {"DBX": 1, "DBB": 8, "DBW": 16, "DBD": 32}[kind]
        return {
            "area": "DB", "db": db, "start": num,
            "bit": int(bit) if bit is not None else (0 if kind == "DBX" else None),
            "width_hint": width,
        }
    m = _RE_M.match(s)
    if m:
        token, num, bit = m.group(1), int(m.group(2)), m.group(3)
        area = _AREA_ALIAS.get(token)
        if not area:
            raise AddressError(f"无法识别的 S7 区域：{token}")
        last = token[-1]
        width = {"B": 8, "W": 16, "D": 32}.get(last, 1)
        if token in ("M", "I", "E", "Q", "A", "PI", "PQ"):
            width = 1
        return {
            "area": area, "db": 0, "start": num,
            "bit": int(bit) if bit is not None else (0 if width == 1 else None),
            "width_hint": width,
        }
    raise AddressError(f"无法识别的 S7 地址：{raw}（示例：DB1.DBD0 / DB1.DBX0.0 / MW10 / Q0.0 / VW100）")


# ------------------------------------------------------------------ 三菱 MC
_MC_BIT = {"M", "X", "Y", "B", "F", "V", "L", "S", "SM", "TS", "TC", "CS", "CC", "SB", "DX", "DY"}
_MC_WORD = {"D", "W", "R", "ZR", "SD", "TN", "CN", "STN", "STC", "SW", "Z"}
_RE_MC = re.compile(r"^([A-Z]{1,2})([0-9A-F]+)$")


_MC_HEX = {"X", "Y", "B", "W", "SB", "SW", "DX", "DY"}


def parse_mitsubishi(raw: str) -> tuple[str, str, bool]:
    """返回 (软元件, 编号字符串, 是否位软元件)。编号按三菱规则：X/Y/B/W 为十六进制，其余十进制。"""
    s = str(raw or "").strip().upper().replace(" ", "")
    if not s:
        raise AddressError("三菱地址为空")
    m = _RE_MC.match(s)
    if not m:
        raise AddressError(f"无法识别的三菱地址：{raw}（示例：D100 / M100 / X0）")
    dev, num = m.group(1), m.group(2)
    if dev not in _MC_BIT and dev not in _MC_WORD:
        raise AddressError(f"不支持的软元件：{dev}")
    if dev in _MC_HEX:
        int(num, 16)          # 校验
    else:
        int(num, 10)
    return dev, num, dev in _MC_BIT


def mitsubishi_shift(dev: str, num: str, offset: int) -> str:
    """在软元件地址上偏移 n 个字/位，返回新的完整地址（如 D100 + 2 -> D102）。"""
    base = 16 if dev in _MC_HEX else 10
    value = int(num, base) + offset
    return f"{dev}{value:X}" if base == 16 else f"{dev}{value}"