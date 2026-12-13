"""西门子 S7 驱动（S7-200 SMART / 300 / 400 / 1200 / 1500），基于 snap7。"""
from __future__ import annotations

from typing import Any

from .addr import AddressError, parse_siemens
from .base import BaseDriver, DriverError, TagError, byte_size, decode_bytes, encode_bytes

try:                                        # pragma: no cover - 运行环境相关
    import snap7
    from snap7.type import Area
    SNAP7_OK = True
    SNAP7_ERR = ""
except Exception as exc:                    # noqa: BLE001
    snap7 = None
    Area = None
    SNAP7_OK = False
    SNAP7_ERR = str(exc)

_AREA_MAP = {"DB": "DB", "MK": "MK", "PE": "PE", "PA": "PA"}


def _auto_type(width_hint: int, bit: int | None) -> str:
    if bit is not None and width_hint == 1:
        return "bool"
    if width_hint == 32:
        return "float32"
    if width_hint == 8:
        return "uint8"
    return "int16"


class SiemensS7Driver(BaseDriver):
    key = "siemens_s7"
    name = "西门子 S7"
    desc = "S7-1200/1500/300/400/200 SMART 以太网通讯（S7 协议，端口 102）"
    address_hint = "DB1.DBD0（REAL）｜DB1.DBW2（INT）｜DB1.DBX4.0（BOOL）｜MW10｜VW100（200 SMART）"
    addr_help = [
        {"value": "DB1.DBD0", "label": "DB 块双字（REAL/DINT）", "note": "最常用；DBD 表示 32 位，从第 0 字节开始"},
        {"value": "DB1.DBW2", "label": "DB 块字（INT/WORD）", "note": "16 位，占 2 字节，地址要按 2 递增"},
        {"value": "DB1.DBX4.0", "label": "DB 块位（BOOL）", "note": "字节.位，位号 0~7"},
        {"value": "MW10", "label": "M 区字", "note": "内部中间寄存器，MW 也可写 MD/MB、M10.0"},
        {"value": "VW100", "label": "200 SMART 的 V 区字", "note": "等价 DB1.DBW100；VB/VD 同理，V100.3 是位"},
        {"value": "VD100", "label": "200 SMART 的 V 区双字", "note": "等价 DB1.DBD100，REAL 时数据类型选 float32"},
        {"value": "IW64", "label": "输入区字", "note": "模拟量输入常用 IW，也可写 I0.0 / IB0"},
        {"value": "Q0.0", "label": "输出区位", "note": "Q 区可写，用于启停反馈类调试"},
    ]
    addr_tips = [
        "S7-1200/1500 必须在 TIA 里勾选「允许来自远程伙伴的 PUT/GET 通信访问」，否则连上也读不到数据。",
        "数据块要取消「优化的块访问」（右键 DB → 属性），否则没有固定偏移，DB1.DBD0 这种地址无效。",
        "S7-200 SMART 需要在系统块里启用 GET/PUT，机架 0、槽 1。",
        "S7-200 SMART 的 V 区就是 DB1：VW100 等价 DB1.DBW100。两种写法都能填，保存时统一存成 DB1 形式。",
        "S7-200 SMART 通过 PUT/GET 实际只开放 V 区，M/I/Q 区大概率读不到（1200/1500 没有这个限制）。",
        "要在外部看定时器 T / 计数器 C 的当前值：先在 PLC 程序里 MOVW T37, VW200 搬到 V 区，再建 DB1.DBW200 点位。",
        "REAL 用 DBD 且数据类型选 float32；INT 用 DBW 且选 int16，地址错开 2 字节，不要重叠。",
        "连不上先看 IP 能否 ping 通、102 端口是否被防火墙拦、机架槽号是否填对。",
    ]
    fields = [
        {"key": "host", "label": "PLC IP 地址", "type": "text", "default": "192.168.0.1", "required": True},
        {"key": "rack", "label": "机架号 Rack", "type": "number", "default": 0,
         "help": "S7-1200/1500 一般为 0，S7-300 常见 0，S7-400 常见 0~3"},
        {"key": "slot", "label": "槽号 Slot", "type": "number", "default": 1,
         "help": "S7-1200/1500 填 1；S7-300 填 2；S7-400 按硬件组态"},
        {"key": "port", "label": "端口", "type": "number", "default": 102},
        {"key": "timeout", "label": "超时（秒）", "type": "number", "default": 3, "step": 0.5},
    ]

    def connect(self) -> None:
        if not SNAP7_OK:
            raise DriverError(f"snap7 组件不可用：{SNAP7_ERR}")
        self.client = snap7.Client()
        try:
            self.client.connect(
                str(self.cfg.get("host", "")),
                int(self.cfg.get("rack", 0) or 0),
                int(self.cfg.get("slot", 1) or 1),
                int(self.cfg.get("port", 102) or 102),
            )
        except Exception as exc:            # noqa: BLE001
            raise DriverError(f"连接 PLC 失败：{exc}") from exc
        if not self.client.get_connected():
            raise DriverError("PLC 未建立连接，请确认 IP、机架槽号和 PUT/GET 权限")

    def close(self) -> None:
        try:
            self.client.disconnect()
        except Exception:                   # noqa: BLE001
            pass

    # ------------------------------------------------------------ 读
    def _area(self, key: str):
        return getattr(Area, _AREA_MAP.get(key, "DB"))

    def _read_one(self, tag: dict):
        info = parse_siemens(tag.get("address", ""))
        dtype = tag.get("data_type") or "auto"
        if dtype == "auto":
            dtype = _auto_type(info["width_hint"], info["bit"])
        bit = info["bit"] if dtype == "bool" else None
        size = 1 if bit is not None else max(1, self._size(dtype, tag.get("length") or 0))
        try:
            data = self.client.read_area(self._area(info["area"]), info["db"], info["start"], size)
        except Exception as exc:            # noqa: BLE001
            raise DriverError(f"读取 {tag.get('address')} 失败：{exc}") from exc
        if not data:
            raise TagError(f"{tag.get('address')} 返回空数据")
        if bit is not None:
            return bool(data[0] & (1 << bit))
        return decode_bytes(bytes(data), dtype, tag.get("word_order", "auto"))

    @staticmethod
    def _size(dtype: str, length: int) -> int:
        return byte_size(dtype, length)

    # ------------------------------------------------------------ 读取（连续块合并）
    _MAX_GAP = 8        # 两个点位之间允许跳过的字节数（合并进同一次读）
    _MAX_SPAN = 200     # 单次读的最大字节数（S7 PDU 限制，留余量）

    def _describe(self, tag: dict) -> dict:
        info = parse_siemens(tag.get("address", ""))
        dtype = tag.get("data_type") or "auto"
        if dtype == "auto":
            dtype = _auto_type(info["width_hint"], info["bit"])
        bit = info["bit"] if dtype == "bool" else None
        size = 1 if bit is not None else max(1, byte_size(dtype, tag.get("length") or 0))
        return {
            "tag": tag, "info": info, "dtype": dtype, "bit": bit, "size": size,
            "start": info["start"], "end": info["start"] + size,
        }

    def _read_single(self, desc: dict, out: dict) -> None:
        """单点读取（块读失败时的退路，也用于不连续的点位）。"""
        tag = desc["tag"]
        try:
            data = self.client.read_area(self._area(desc["info"]["area"]), desc["info"]["db"],
                                        desc["start"], desc["size"])
            if not data:
                tag["_error"] = f"{tag.get('address')} 返回空数据"
                return
            raw = bytes(data)
            if desc["bit"] is not None:
                value = bool(raw[0] & (1 << desc["bit"]))
            else:
                value = decode_bytes(raw, desc["dtype"], tag.get("word_order", "auto"))
            out[tag["id"]] = self._scale(tag, value)
        except Exception as exc:                # noqa: BLE001
            tag["_error"] = f"读取 {tag.get('address')} 失败：{exc}"

    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        out: dict[int, Any] = {}
        descs: list[dict] = []
        for tag in tags:
            try:
                descs.append(self._describe(tag))
            except AddressError as exc:
                tag["_error"] = str(exc)
        if not descs:
            return out

        # 按 (区域, DB 号) 分组，再把地址接近的点位合并成一次读
        groups: dict[tuple[str, int], list[dict]] = {}
        for desc in descs:
            groups.setdefault((desc["info"]["area"], desc["info"]["db"]), []).append(desc)

        for (area, db), items in groups.items():
            items.sort(key=lambda d: d["start"])
            blocks: list[dict] = []
            for item in items:
                last = blocks[-1] if blocks else None
                if (last and item["start"] <= last["end"] + self._MAX_GAP
                        and max(last["end"], item["end"]) - last["start"] <= self._MAX_SPAN):
                    last["end"] = max(last["end"], item["end"])
                    last["items"].append(item)
                else:
                    blocks.append({"start": item["start"], "end": item["end"], "items": [item]})

            for block in blocks:
                size = block["end"] - block["start"]
                try:
                    data = self.client.read_area(self._area(area), db, block["start"], size)
                except Exception:              # noqa: BLE001  块读失败：逐点重试，避免坏点连坐
                    for item in block["items"]:
                        self._read_single(item, out)
                    continue
                if not data:
                    for item in block["items"]:
                        item["tag"]["_error"] = "返回空数据"
                    continue
                raw = bytes(data)
                if len(raw) < size:            # 长度不足的一律退回单点读
                    for item in block["items"]:
                        self._read_single(item, out)
                    continue
                for item in block["items"]:
                    offset = item["start"] - block["start"]
                    chunk = raw[offset:offset + item["size"]]
                    try:
                        if item["bit"] is not None:
                            value = bool(chunk[0] & (1 << item["bit"]))
                        else:
                            value = decode_bytes(chunk, item["dtype"], item["tag"].get("word_order", "auto"))
                        out[item["tag"]["id"]] = self._scale(item["tag"], value)
                    except Exception as exc:   # noqa: BLE001
                        item["tag"]["_error"] = f"解码 {item['tag'].get('address')} 失败：{exc}"
        return out

    # ------------------------------------------------------------ 写
    def write_tag(self, tag: dict, value: Any) -> None:
        info = parse_siemens(tag.get("address", ""))
        dtype = tag.get("data_type") or "auto"
        if dtype == "auto":
            dtype = _auto_type(info["width_hint"], info["bit"])
        try:
            if dtype == "bool":
                bit = info["bit"] or 0
                data = self.client.read_area(self._area(info["area"]), info["db"], info["start"], 1)
                byte = data[0]
                byte = (byte | (1 << bit)) if value else (byte & ~(1 << bit))
                self.client.write_area(self._area(info["area"]), info["db"], info["start"], bytearray([byte]))
            else:
                payload = encode_bytes(value, dtype, tag.get("word_order", "auto"), tag.get("length") or 0)
                self.client.write_area(self._area(info["area"]), info["db"], info["start"], bytearray(payload))
        except Exception as exc:            # noqa: BLE001
            raise DriverError(f"写入 {tag.get('address')} 失败：{exc}") from exc