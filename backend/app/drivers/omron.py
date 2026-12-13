"""欧姆龙 FINS 驱动（CS/CJ/CP/NJ/NX 系列，FINS/TCP 9600 或 FINS/UDP 9600）。

直接用 socket 按 FINS 帧格式收发，不依赖第三方库：

    D100      数据区 DM 字
    D100.3    DM 第 100 字第 3 位
    W1.02     工作区 W1 第 2 位
    CIO100    CIO 区字（也接受 C100）
    H10       保持区字

32 位数据（INT32/REAL）在欧姆龙里是「低字在前」，与三菱一致，可用点位
的字序设置切换。相邻的 D/H/W 地址会合并成一次 FINS 读命令，减少往返。
"""
from __future__ import annotations

import re
import socket
import struct
from typing import Any

from .base import BaseDriver, DriverError, TagError, decode_bytes, encode_bytes, word_count

# 区域名 -> FINS 数据区代码
AREAS = {
    "D": 0x82, "DM": 0x82,
    "W": 0xB1, "WR": 0xB1,
    "H": 0xB2, "HR": 0xB2,
    "A": 0xB3, "AR": 0xB3,
    "CIO": 0xB0, "C": 0xB0,
}

_RE_ADDR = re.compile(r"^([A-Z]+)\s*(\d+)(?:\s*\.\s*(\d{1,2}))?$")

CMD_CONNECT = 0x00000000
CMD_FRAME = 0x00000002
CMD_FRAME_RES = 0x00000003
MRC_MEMORY = 0x01
SRC_READ = 0x01
SRC_WRITE = 0x02

_MAX_WORDS = 128            # 单次读的最大字数（协议上限 999，取小值更兼容老 PLC）
_WORD_GAP = 16              # 地址间隔小于该值仍合并成一次读


def parse_fins(raw: str) -> tuple[int, int, int | None]:
    """返回 (区域代码, 字地址, 位号或 None)。"""
    s = str(raw or "").strip().upper().replace(" ", "")
    m = _RE_ADDR.match(s)
    if not m:
        raise TagError(f"无法识别的 FINS 地址：{raw}（示例：D100 / D100.3 / W1.02 / CIO100）")
    area_name, num, bit = m.group(1), int(m.group(2)), m.group(3)
    if area_name not in AREAS:
        raise TagError(f"不支持的区域：{area_name}（支持 D / W / H / A / CIO）")
    if bit is not None and not (0 <= int(bit) <= 15):
        raise TagError(f"位号超出范围：{raw}（0~15）")
    return AREAS[area_name], num, (int(bit) if bit is not None else None)


class FinsClient:
    """FINS 客户端：transport='tcp' 走 FINS/TCP 握手封装，'udp' 直接发 FINS 帧。"""

    def __init__(self, host: str, port: int, timeout: float, node: int = 0,
                 da1: int = 0, transport: str = "tcp"):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.node = node & 0xFF             # 本机节点 SA1
        self.da1 = da1 & 0xFF               # 目标节点 DA1（PLC）
        self.transport = (transport or "tcp").lower()
        self.sock: socket.socket | None = None
        self.sid = 0

    # ---------------------------------------------------------- 底层收发
    def _recv_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise DriverError("连接被对方关闭")
            buf += chunk
        return buf

    def open(self) -> None:
        try:
            if self.transport == "udp":
                self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self.sock.settimeout(self.timeout)
                self.sock.connect((self.host, self.port))
            else:
                self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
                self.sock.settimeout(self.timeout)
        except OSError as exc:
            raise DriverError(f"连接 {self.host}:{self.port} 失败：{exc}") from exc
        if self.transport != "udp":
            self._handshake()

    def _handshake(self) -> None:
        payload = struct.pack(">III", CMD_CONNECT, 0, 0)
        self.sock.sendall(b"FINS" + struct.pack(">I", len(payload)) + payload)
        head = self._recv_exact(8)
        if head[:4] != b"FINS":
            raise DriverError("FINS 握手失败：返回帧头不对")
        length = struct.unpack(">I", head[4:8])[0]
        body = self._recv_exact(length)
        if len(body) < 8:
            raise DriverError("FINS 握手失败：返回长度不足")
        err = struct.unpack(">I", body[4:8])[0]
        if err:
            raise DriverError(f"FINS 握手被拒绝，错误码 {err}")
        # 返回体第 8~12 字节是 PLC 分配给客户端的节点号
        if len(body) >= 12:
            self.node = struct.unpack(">I", body[8:12])[0] & 0xFF

    def close(self) -> None:
        try:
            if self.sock:
                self.sock.close()
        finally:
            self.sock = None

    # ---------------------------------------------------------- 命令
    def request(self, mrc: int, src: int, data: bytes) -> bytes:
        if not self.sock:
            raise DriverError("FINS 连接未建立")
        self.sid = (self.sid + 1) & 0xFF
        fins = bytes([
            0x80, 0x00, 0x02,           # ICF, RSV, GCT
            0x00, self.da1, 0x00,       # DNA(网络0), DA1(PLC节点), DA2(单元0)
            0x00, self.node, 0x00,      # SNA, SA1, SA2
            self.sid,                   # SID
            mrc, src,                   # 主/子命令
        ]) + data

        if self.transport == "udp":
            self.sock.sendall(fins)
            resp = self._recv_exact(14)
            if len(resp) < 14:
                raise DriverError("FINS/UDP 返回帧过短")
            return self._check(resp)
        payload = struct.pack(">I", CMD_FRAME) + fins
        self.sock.sendall(b"FINS" + struct.pack(">I", len(payload)) + payload)

        head = self._recv_exact(8)
        if head[:4] != b"FINS":
            raise DriverError("FINS 返回帧头异常")
        length = struct.unpack(">I", head[4:8])[0]
        body = self._recv_exact(length)
        if len(body) < 4:
            raise DriverError("FINS 返回长度不足")
        command = struct.unpack(">I", body[:4])[0]
        if command != CMD_FRAME_RES:
            raise DriverError(f"FINS 返回命令异常：0x{command:08X}")
        return self._check(body[4:])

    @staticmethod
    def _check(resp: bytes) -> bytes:
        if len(resp) < 14:
            raise DriverError("FINS 返回帧过短")
        mres, sres = resp[12], resp[13]
        if mres or sres:
            raise DriverError(f"FINS 命令执行失败（MRES=0x{mres:02X} SRES=0x{sres:02X}）")
        return resp[14:]


class OmronFinsDriver(BaseDriver):
    key = "omron_fins"
    name = "欧姆龙 FINS"
    desc = "CS/CJ/CP/NJ/NX 系列以太网 FINS（默认 FINS/TCP 9600，可选 UDP）"
    address_hint = "D100（DM 字）｜D100.3（DM 位）｜W1.02（工作区位）｜CIO100｜H10"
    addr_help = [
        {"value": "D100", "label": "DM 区字", "note": "最常用的数据区，可读可写"},
        {"value": "D100.3", "label": "DM 区的位", "note": "字地址.位号（0~15）"},
        {"value": "W1.02", "label": "工作区（WR）字/位", "note": "W1.02 表示 W1 的第 2 位"},
        {"value": "CIO100", "label": "CIO 区（输入输出继电器）", "note": "也可简写 C100"},
        {"value": "H10", "label": "保持继电器区", "note": "H 区，可写"},
        {"value": "A10", "label": "辅助继电器区", "note": "A 区，常用于状态位"},
    ]
    addr_tips = [
        "FINS 走 UDP 9600 或 TCP 9600，先确认 PLC 内置以太网单元的 FINS 节点号（DA1）填对。",
        "D 区与 E 区（扩展 DM）分开，本驱动目前支持 D / W / H / A / CIO；E 区地址请先映射到 D。",
        "位地址写法是「字.位」，位号 0~15；不要写 D100.16。",
        "CX-Programmer 里看到的地址可以直接抄，D100 就是 DM100。",
    ]
    fields = [
        {"key": "host", "label": "PLC IP 地址", "type": "text", "default": "192.168.250.1", "required": True},
        {"key": "port", "label": "端口", "type": "number", "default": 9600},
        {"key": "transport", "label": "传输方式", "type": "select", "default": "tcp",
         "options": [{"value": "tcp", "label": "FINS/TCP（推荐）"},
                     {"value": "udp", "label": "FINS/UDP（老机型/不支持TCP时）"}]},
        {"key": "da1", "label": "PLC 节点号 DA1", "type": "number", "default": 0,
         "help": "以太网直连一般填 0；多节点网络填 PLC 的实际节点号（IP 末位常见）"},
        {"key": "node", "label": "本机节点号", "type": "number", "default": 0,
         "help": "一般填 0 由 PLC 自动分配（仅 FINS/TCP 握手时有效）"},
        {"key": "timeout", "label": "超时（秒）", "type": "number", "default": 2, "step": 0.5},
    ]

    def __init__(self, config: dict | None):
        super().__init__(config)
        self.client: FinsClient | None = None

    def connect(self) -> None:
        self.client = FinsClient(
            str(self.cfg.get("host") or ""),
            int(self._num("port", 9600, int)),
            float(self._num("timeout", 2, float)),
            int(self._num("node", 0, int)),
            int(self._num("da1", 0, int)),
            str(self.cfg.get("transport", "tcp") or "tcp"),
        )
        self.client.open()

    def close(self) -> None:
        if self.client:
            self.client.close()

    # ---------------------------------------------------------- 读
    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        out: dict[int, Any] = {}
        plans = []
        for tag in tags:
            try:
                area, addr, bit = parse_fins(tag.get("address", ""))
            except TagError as exc:
                tag["_error"] = str(exc)
                continue
            dtype = tag.get("data_type") or "auto"
            if dtype == "auto":
                dtype = "bool" if bit is not None else "uint16"
            if dtype == "bool" or bit is not None:
                plans.append({"tag": tag, "area": area, "start": addr, "bit": bit,
                              "dtype": "bool", "words": 1, "single": True})
                continue
            plans.append({"tag": tag, "area": area, "start": addr, "bit": None, "dtype": dtype,
                          "words": word_count(dtype, tag.get("length") or 0), "single": False})

        # ---- 字地址：相邻地址合并成一次 FINS 读
        for block in self._group([p for p in plans if not p["single"]]):
            start = block[0]["start"]
            span = block[-1]["start"] + block[-1]["words"] - start
            try:
                data = self.client.request(MRC_MEMORY, SRC_READ,
                                           struct.pack(">BHBH", block[0]["area"], start, 0, span))
            except DriverError:
                data = None                 # 整块失败逐点重读，避免个别地址写错拖垮整屏
            if data is None:
                for p in block:
                    self._read_single(p, out)
                continue
            for p in block:
                off = (p["start"] - start) * 2
                chunk = data[off:off + p["words"] * 2]
                if len(chunk) < p["words"] * 2:
                    p["tag"]["_error"] = "返回字数不足"
                    continue
                try:
                    out[p["tag"]["id"]] = self._scale(p["tag"], self._decode(p, chunk))
                except TagError as exc:
                    p["tag"]["_error"] = str(exc)

        # ---- 位地址：逐点读（位地址跨字合并容易出错，量也不大）
        for p in plans:
            if p["single"]:
                self._read_single(p, out)
        return out

    @staticmethod
    def _group(plans: list[dict]) -> list[list[dict]]:
        blocks: list[list[dict]] = []
        for area in {p["area"] for p in plans}:
            items = sorted([p for p in plans if p["area"] == area], key=lambda p: p["start"])
            cur: list[dict] = []
            for p in items:
                if not cur:
                    cur = [p]
                    continue
                end = cur[-1]["start"] + cur[-1]["words"]
                if p["start"] - end <= _WORD_GAP and p["start"] + p["words"] - cur[0]["start"] <= _MAX_WORDS:
                    cur.append(p)
                else:
                    blocks.append(cur)
                    cur = [p]
            if cur:
                blocks.append(cur)
        return blocks

    def _read_single(self, plan: dict, out: dict) -> None:
        tag = plan["tag"]
        try:
            if plan["dtype"] == "bool":
                bit_no = plan["bit"] if plan["bit"] is not None else 0
                data = self.client.request(MRC_MEMORY, SRC_READ,
                                           struct.pack(">BHBH", plan["area"], plan["start"], bit_no, 1))
                if not data:
                    raise TagError("返回空数据")
                out[tag["id"]] = self._scale(tag, bool(data[0] & 0x01))
                return
            data = self.client.request(MRC_MEMORY, SRC_READ,
                                       struct.pack(">BHBH", plan["area"], plan["start"], 0, plan["words"]))
            if len(data) < plan["words"] * 2:
                raise TagError("返回字数不足")
            out[tag["id"]] = self._scale(tag, self._decode(plan, data[:plan["words"] * 2]))
        except TagError as exc:
            tag["_error"] = str(exc)
        except DriverError:
            raise
        except Exception as exc:            # noqa: BLE001
            tag["_error"] = f"读取 {tag.get('address')} 失败：{exc}"

    @staticmethod
    def _decode(plan: dict, chunk: bytes) -> Any:
        dtype = plan["dtype"]
        if dtype == "bool":
            return bool(chunk[0] & 0x01)
        order = plan["tag"].get("word_order") or "auto"
        order = "little" if order in ("auto", "", None) else order
        return decode_bytes(chunk, dtype, order)

    # ---------------------------------------------------------- 写
    def write_tag(self, tag: dict, value: Any) -> None:
        area, addr, bit = parse_fins(tag.get("address", ""))
        dtype = tag.get("data_type") or "auto"
        if dtype == "auto":
            dtype = "bool" if bit is not None else "uint16"
        try:
            if dtype == "bool" or bit is not None:
                bit_no = bit if bit is not None else 0
                if isinstance(value, str):
                    on = value.strip().lower() not in ("0", "false", "off", "")
                else:
                    on = bool(value)
                self.client.request(MRC_MEMORY, SRC_WRITE,
                                    struct.pack(">BHBH", area, addr, bit_no, 1) + bytes([1 if on else 0]))
                return
            order = tag.get("word_order") or "auto"
            order = "little" if order in ("auto", "", None) else order
            payload = encode_bytes(value, dtype, order, tag.get("length") or 0)
            words = word_count(dtype, tag.get("length") or 0)
            payload = payload[:words * 2].ljust(words * 2, b"\x00")
            self.client.request(MRC_MEMORY, SRC_WRITE,
                                struct.pack(">BHBH", area, addr, 0, words) + payload)
        except DriverError:
            raise
        except Exception as exc:            # noqa: BLE001
            raise DriverError(f"写入 {tag.get('address')} 失败：{exc}") from exc