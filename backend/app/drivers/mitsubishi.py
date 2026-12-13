"""三菱 MC 协议驱动（FX5U / Q / L / iQ-R），基于 pymcprotocol，3E/4E 帧。

通讯优化：同一软元件的连续地址合并成一次批量读（FX5U 上 20 个 D 寄存器
从 20 次请求降到 1~2 次），合并失败的块自动退回单点读，保证个别点位
地址写错时不影响整屏。
"""
from __future__ import annotations

from typing import Any

from .addr import AddressError, mitsubishi_shift, parse_mitsubishi
from .base import (
    BaseDriver, DriverError, TagError, decode_bytes, encode_bytes, word_count,
)

try:                                        # pragma: no cover
    import pymcprotocol
    MC_OK = True
    MC_ERR = ""
except Exception as exc:                    # noqa: BLE001
    pymcprotocol = None
    MC_OK = False
    MC_ERR = str(exc)

_MC_MAX_WORDS = 480          # 单次批量读的最大字数（协议上限 960，留一半余量）
_MC_MAX_BITS = 256
_MC_BIT_GAP = 16             # 位地址间隔小于该值仍合并
_MC_WORD_GAP = 8             # 字地址间隔小于该值仍合并

_MC_HEX = {"X", "Y", "B", "W", "SB", "SW", "DX", "DY"}


def _radix(dev: str) -> int:
    return 16 if dev in _MC_HEX else 10


def _fmt(dev: str, value: int) -> str:
    return f"{dev}{value:X}" if _radix(dev) == 16 else f"{dev}{value}"


class MitsubishiMcDriver(BaseDriver):
    key = "mitsubishi_mc"
    name = "三菱 MC 协议"
    desc = "FX5U / Q / L / iQ-R 以太网通讯（MC 协议，端口 6000）"
    address_hint = "D100（字）｜M100（位）｜X0 / Y0（十六进制位）｜W1A"
    addr_help = [
        {"value": "D100", "label": "数据寄存器（字）", "note": "最常用，INT/UINT/REAL 都放这里"},
        {"value": "D200", "label": "数据寄存器（浮点起始）", "note": "REAL 占 D200、D201 两个寄存器"},
        {"value": "M100", "label": "内部继电器（位）", "note": "BOOL 用它，填 0/1"},
        {"value": "X0", "label": "输入（位，十六进制）", "note": "X0~X7 之后是 X8…XF，再进位 X10"},
        {"value": "Y0", "label": "输出（位，十六进制）", "note": "可写，X/Y/B/W 编号都是十六进制"},
        {"value": "W1A", "label": "链接寄存器（字）", "note": "十六进制编号，W1A 不是 W10"},
    ]
    addr_tips = [
        "X / Y / B / W 是十六进制编号，D / M / R / ZR 是十进制编号，抄错进制会读到别的软元件。",
        "FX5U 要在 GX Works3 里开启「SLMP / MC 协议」并设定端口（默认 6000），Q 系列用内置以太网参数。",
        "帧格式和 PLC 侧要一致：Q/L/FX5U 一般用 3E 帧，iQ-R 用 4E 帧。",
        "REAL 占两个 D 寄存器，起始地址写偶数（D200），字序不对时在点位上切换「字序」。",
        "读不到先确认 PLC 的 IP、子网是否同网段，以及是否被防火墙拦截 6000 端口。",
    ]
    fields = [
        {"key": "host", "label": "PLC IP 地址", "type": "text", "default": "192.168.0.10", "required": True},
        {"key": "port", "label": "端口", "type": "number", "default": 6000},
        {"key": "frame", "label": "帧格式", "type": "select", "default": "3E",
         "options": [{"value": "3E", "label": "3E 帧（Q/L/FX5U 常用）"},
                     {"value": "4E", "label": "4E 帧（iQ-R）"}]},
        {"key": "plctype", "label": "PLC 系列", "type": "select", "default": "Q",
         "options": [{"value": "Q", "label": "Q / L / FX5U"}, {"value": "iQR", "label": "iQ-R"}]},
        {"key": "commtype", "label": "通讯格式", "type": "select", "default": "binary",
         "options": [{"value": "binary", "label": "二进制（推荐）"}, {"value": "ascii", "label": "ASCII"}]},
        {"key": "timeout", "label": "超时（秒）", "type": "number", "default": 3, "step": 0.5},
    ]

    def connect(self) -> None:
        if not MC_OK:
            raise DriverError(f"pymcprotocol 组件不可用：{MC_ERR}")
        frame = str(self.cfg.get("frame", "3E") or "3E").upper()
        plctype = str(self.cfg.get("plctype", "Q") or "Q")
        commtype = str(self.cfg.get("commtype", "binary") or "binary")
        try:
            client = pymcprotocol.Type4E() if frame == "4E" else pymcprotocol.Type3E()
            try:
                client.setaccessopt(commtype=commtype, plctype=plctype)
            except TypeError:               # 老版本 pymcprotocol 只接受通信格式
                client.setaccessopt(commtype=commtype)
            client.connect(str(self.cfg.get("host", "")), int(self.cfg.get("port", 6000) or 6000))
            if hasattr(client, "set_timeout"):
                client.set_timeout(float(self.cfg.get("timeout", 3) or 3))
        except Exception as exc:            # noqa: BLE001
            raise DriverError(f"连接三菱 PLC 失败：{exc}") from exc
        self.client = client

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:                   # noqa: BLE001
            pass

    # ------------------------------------------------------------ 读
    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        """先按软元件合并批量读，剩下没读到的再单点兜底。"""
        out: dict[int, Any] = {}
        plans = []
        for tag in tags:
            try:
                dev, num, is_bit = parse_mitsubishi(tag.get("address", ""))
            except AddressError as exc:
                tag["_error"] = str(exc)
                continue
            dtype = tag.get("data_type") or "auto"
            if dtype == "auto":
                dtype = "bool" if is_bit else "int16"
            plans.append({
                "tag": tag, "dev": dev, "start": int(num, _radix(dev)), "is_bit": is_bit,
                "dtype": dtype, "words": 1 if dtype in ("bool", "int16", "uint16")
                else word_count(dtype, tag.get("length") or 0),
            })

        # ---- 字软元件：连续地址合并
        word_plans = [p for p in plans if not p["is_bit"]]
        for block in self._group(word_plans, _MC_WORD_GAP, _MC_MAX_WORDS):
            start = block[0]["start"]
            span = block[-1]["start"] + block[-1]["words"] - start
            try:
                values = self.client.batchread_wordunits(
                    headdevice=_fmt(block[0]["dev"], start), readsize=span)
            except Exception:               # noqa: BLE001 —— 整块失败就逐点重读
                values = None
            if values is None:
                for p in block:
                    self._single_word(p, out)
                continue
            for p in block:
                off = p["start"] - start
                chunk = values[off:off + p["words"]]
                if len(chunk) < p["words"]:
                    p["tag"]["_error"] = "返回字数不足"
                    continue
                try:
                    out[p["tag"]["id"]] = self._scale(p["tag"], self._decode(p, chunk))
                except TagError as exc:
                    p["tag"]["_error"] = str(exc)

        # ---- 位软元件：连续位合并（X/Y 十六进制地址同样按数值连续性判断）
        bit_plans = [p for p in plans if p["is_bit"]]
        for block in self._group(bit_plans, _MC_BIT_GAP, _MC_MAX_BITS):
            start = block[0]["start"]
            span = block[-1]["start"] - start + 1
            try:
                values = self.client.batchread_bitunits(
                    headdevice=_fmt(block[0]["dev"], start), readsize=span)
            except Exception:               # noqa: BLE001
                values = None
            if values is None:
                for p in block:
                    try:
                        v = self.client.batchread_bitunits(
                            headdevice=_fmt(p["dev"], p["start"]), readsize=1)
                        out[p["tag"]["id"]] = self._scale(p["tag"], bool(v[0]))
                    except Exception as exc:  # noqa: BLE001
                        p["tag"]["_error"] = f"读取失败：{exc}"
                continue
            for p in block:
                idx = p["start"] - start
                if idx >= len(values):
                    p["tag"]["_error"] = "返回位数不足"
                    continue
                out[p["tag"]["id"]] = self._scale(p["tag"], bool(values[idx]))
        return out

    @staticmethod
    def _group(plans: list[dict], gap: int, max_span: int) -> list[list[dict]]:
        """按 (软元件, 地址连续性) 把点位切成若干批次。"""
        blocks: list[list[dict]] = []
        for dev in {p["dev"] for p in plans}:
            items = sorted([p for p in plans if p["dev"] == dev], key=lambda p: p["start"])
            cur: list[dict] = []
            for p in items:
                if not cur:
                    cur = [p]
                    continue
                end = cur[-1]["start"] + cur[-1].get("words", 1)
                if p["start"] - end <= gap and p["start"] + p.get("words", 1) - cur[0]["start"] <= max_span:
                    cur.append(p)
                else:
                    blocks.append(cur)
                    cur = [p]
            if cur:
                blocks.append(cur)
        return blocks

    def _single_word(self, plan: dict, out: dict) -> None:
        tag = plan["tag"]
        try:
            values = self.client.batchread_wordunits(
                headdevice=_fmt(plan["dev"], plan["start"]), readsize=plan["words"])
            out[tag["id"]] = self._scale(tag, self._decode(plan, values))
        except (TagError, AddressError) as exc:
            tag["_error"] = str(exc)
        except Exception as exc:            # noqa: BLE001
            tag["_error"] = f"读取 {tag.get('address')} 失败：{exc}"

    @staticmethod
    def _decode(plan: dict, words: list[int]) -> Any:
        dtype = plan["dtype"]
        if dtype == "bool":
            return bool(words[0])
        if dtype in ("int16", "uint16"):
            value = int(words[0])
            if dtype == "uint16":
                return value & 0xFFFF
            if value < 0:                   # 有些版本直接返回有符号数
                return value
            return value - 0x10000 if value & 0x8000 else value
        payload = b"".join(int(w & 0xFFFF).to_bytes(2, "big") for w in words)
        order = plan["tag"].get("word_order") or "auto"
        order = "little" if order in ("auto", "", None) else order
        return decode_bytes(payload, dtype, order)

    # ------------------------------------------------------------ 写
    def write_tag(self, tag: dict, value: Any) -> None:
        dev, num, is_bit = parse_mitsubishi(tag.get("address", ""))
        dtype = tag.get("data_type") or "auto"
        addr = f"{dev}{num}"
        if dtype == "auto":
            dtype = "bool" if is_bit else "int16"
        try:
            if is_bit or dtype == "bool":
                self.client.batchwrite_bitunits(headdevice=addr, values=[1 if value else 0])
                return
            order = tag.get("word_order") or "auto"
            order = "little" if order in ("auto", "", None) else order
            payload = encode_bytes(value, dtype, order, tag.get("length") or 0)
            words = [int.from_bytes(payload[i:i + 2], "big") for i in range(0, len(payload), 2)]
            self.client.batchwrite_wordunits(headdevice=addr, values=words)
        except Exception as exc:            # noqa: BLE001
            raise DriverError(f"写入 {tag.get('address')} 失败：{exc}") from exc


__all__ = ["MitsubishiMcDriver", "mitsubishi_shift"]