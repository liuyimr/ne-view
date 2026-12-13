"""Modbus 驱动（TCP / RTU 共用一套解码逻辑，按功能码自动分块批量读）。"""
from __future__ import annotations

from typing import Any

from .addr import AddressError, parse_modbus
from .base import BaseDriver, DriverError, TagError, decode_bytes, encode_bytes, word_count

MAX_GAP = 8          # 相邻点位间隔多少个寄存器以内合并成一次读
MAX_LEN = 120        # 单次最多读多少个寄存器


class _ModbusBase(BaseDriver):
    address_hint = "40001 或 HR0（保持）｜ 30001 或 IR0（输入）｜ 00001 或 C0（线圈）｜ 10001 或 DI0"
    addr_help = [
        {"value": "40001", "label": "保持寄存器（4 区）", "note": "可读写，写值用这个。40001 = 偏移 0"},
        {"value": "HR0", "label": "保持寄存器（0 基写法）", "note": "与 40001 等价，HR100 就是 40101"},
        {"value": "30001", "label": "输入寄存器（3 区）", "note": "只读，仪表测量值常放这里"},
        {"value": "IR0", "label": "输入寄存器（0 基写法）", "note": "与 30001 等价"},
        {"value": "00001", "label": "线圈（0 区）", "note": "可读写位，用 0/1 开关设备"},
        {"value": "10001", "label": "离散输入（1 区）", "note": "只读位，如限位、运行反馈"},
    ]
    addr_tips = [
        "厂家手册里的「40001」是 1 基编号，本系统会自动减 1 转成协议地址 0，照手册抄即可。",
        "手册给「0 基偏移地址」时用 HR0 这种写法，不要写成 40001，否则会整体错 1 个寄存器。",
        "float32 / int32 占 2 个寄存器：起始地址写首地址即可，字序不对就在点位上改「字序」。",
        "站号（unit）要和设备拨码/参数一致，接 485 总线时波特率、校验位也必须一致。",
    ]

    def _make_client(self):
        raise NotImplementedError

    def connect(self) -> None:
        self.client = self._make_client()
        if not self.client.connect():
            raise DriverError("Modbus 连接失败，请检查 IP/端口 或 串口参数")

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:                      # noqa: BLE001
            pass

    # ------------------------------------------------------------ 读
    def _read_block(self, fc: int, start: int, count: int, unit: int):
        c = self.client
        if fc == 1:
            rr = c.read_coils(start, count=count, device_id=unit)
        elif fc == 2:
            rr = c.read_discrete_inputs(start, count=count, device_id=unit)
        elif fc == 4:
            rr = c.read_input_registers(start, count=count, device_id=unit)
        else:
            rr = c.read_holding_registers(start, count=count, device_id=unit)
        if rr is None or rr.isError():
            raise DriverError(f"Modbus 读取失败（FC{fc} 地址 {start} 数量 {count}）：{rr}")
        return rr

    def _plan(self, tags: list[dict]):
        items = []
        for tag in tags:
            try:
                fc, addr = parse_modbus(tag.get("address", ""))
            except AddressError as exc:
                tag["_error"] = str(exc)
                continue
            cnt = 1 if fc in (1, 2) else word_count(tag.get("data_type", "uint16"), tag.get("length") or 0)
            items.append({"fc": fc, "start": addr, "count": cnt, "tag": tag})
        items.sort(key=lambda it: (it["fc"], it["start"], it["count"]))

        blocks: list[dict] = []
        for it in items:
            end = it["start"] + it["count"]
            if blocks and blocks[-1]["fc"] == it["fc"] and it["start"] <= blocks[-1]["end"] + MAX_GAP \
                    and end - blocks[-1]["start"] <= MAX_LEN:
                blocks[-1]["end"] = max(blocks[-1]["end"], end)
                blocks[-1]["items"].append(it)
            else:
                blocks.append({"fc": it["fc"], "start": it["start"], "end": end, "items": [it]})
        return blocks

    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        unit = int(self.cfg.get("unit", 1) or 1)
        out: dict[int, Any] = {}
        for block in self._plan(tags):
            count = block["end"] - block["start"]
            rr = self._read_block(block["fc"], block["start"], count, unit)
            for it in block["items"]:
                tag = it["tag"]
                offset = it["start"] - block["start"]
                try:
                    if it["fc"] in (1, 2):
                        bits = rr.bits or []
                        raw = 1 if (offset < len(bits) and bits[offset]) else 0
                        value = bool(raw)
                    else:
                        regs = rr.registers[offset:offset + it["count"]]
                        payload = b"".join(int(w).to_bytes(2, "big") for w in regs)
                        value = decode_bytes(
                            payload,
                            tag.get("data_type", "uint16"),
                            tag.get("word_order", "big"),
                        )
                    out[tag["id"]] = self._scale(tag, value)
                except (TagError, IndexError, TypeError, ValueError) as exc:
                    tag["_error"] = str(exc)
        return out

    # ------------------------------------------------------------ 写
    def write_tag(self, tag: dict, value: Any) -> None:
        unit = int(self.cfg.get("unit", 1) or 1)
        fc, addr = parse_modbus(tag.get("address", ""))
        dtype = tag.get("data_type", "uint16")
        if fc in (1, 2):
            rr = self.client.write_coil(addr, bool(value), device_id=unit)
        else:
            payload = encode_bytes(value, dtype, tag.get("word_order", "big"), tag.get("length") or 0)
            count = max(1, len(payload) // 2)
            regs = [int.from_bytes(payload[i:i + 2], "big") for i in range(0, count * 2, 2)]
            if count == 1:
                rr = self.client.write_register(addr, regs[0], device_id=unit)
            else:
                rr = self.client.write_registers(addr, regs, device_id=unit)
        if rr is None or rr.isError():
            raise DriverError(f"Modbus 写入失败：{rr}")


class ModbusTcpDriver(_ModbusBase):
    key = "modbus_tcp"
    name = "Modbus TCP"
    desc = "以太网 Modbus 设备：PLC、仪表、变频器、网关等，端口默认 502"
    fields = [
        {"key": "host", "label": "IP 地址", "type": "text", "default": "192.168.1.10", "required": True},
        {"key": "port", "label": "端口", "type": "number", "default": 502},
        {"key": "unit", "label": "站号 / 从站地址", "type": "number", "default": 1},
        {"key": "timeout", "label": "超时（秒）", "type": "number", "default": 3, "step": 0.5},
    ]

    def _make_client(self):
        from pymodbus.client import ModbusTcpClient

        return ModbusTcpClient(
            host=str(self.cfg.get("host", "127.0.0.1")),
            port=int(self.cfg.get("port", 502) or 502),
            timeout=float(self.cfg.get("timeout", 3) or 3),
            retries=1,
        )


class ModbusRtuDriver(_ModbusBase):
    key = "modbus_rtu"
    name = "Modbus RTU"
    desc = "RS485/RS232 串口设备，支持 USB 转 485 模块"
    fields = [
        {"key": "port", "label": "串口号", "type": "text", "default": "COM3",
         "help": "Windows 如 COM3，Linux 如 /dev/ttyUSB0"},
        {"key": "baudrate", "label": "波特率", "type": "select", "default": 9600,
         "options": [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200]},
        {"key": "parity", "label": "校验位", "type": "select", "default": "N",
         "options": [{"value": "N", "label": "无校验 N"}, {"value": "E", "label": "偶校验 E"},
                     {"value": "O", "label": "奇校验 O"}]},
        {"key": "databits", "label": "数据位", "type": "select", "default": 8, "options": [7, 8]},
        {"key": "stopbits", "label": "停止位", "type": "select", "default": 1, "options": [1, 2]},
        {"key": "unit", "label": "站号 / 从站地址", "type": "number", "default": 1},
        {"key": "timeout", "label": "超时（秒）", "type": "number", "default": 1, "step": 0.1},
    ]

    def _make_client(self):
        from pymodbus.client import ModbusSerialClient

        return ModbusSerialClient(
            port=str(self.cfg.get("port", "COM3")),
            baudrate=int(self.cfg.get("baudrate", 9600) or 9600),
            parity=str(self.cfg.get("parity", "N") or "N"),
            bytesize=int(self.cfg.get("databits", 8) or 8),
            stopbits=int(self.cfg.get("stopbits", 1) or 1),
            timeout=float(self.cfg.get("timeout", 1) or 1),
            retries=1,
        )