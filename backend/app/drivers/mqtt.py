"""MQTT 3.1.1 客户端驱动（纯标准库实现，不引入 paho 等第三方依赖）。

为什么不用 paho：便携包要能整包拷走、离线装得上；多一个依赖就多一层安装风险。
这里只实现订阅侧需要的子集：CONNECT / SUBSCRIBE / PUBLISH(QoS 0,1) / PING / DISCONNECT。

点位地址写法：
    车间/1号线/温度            直接订阅这个主题，载荷是数字或 true/false
    车间/1号线/数据|json:temp   载荷是 JSON 时，取其中某个字段（支持 a.b 与 a.0）
    车间/+/温度                 支持 + 与 # 通配符
写值：向该点位地址对应的主题发布一个数字/布尔值（需要 broker 允许）。
"""
from __future__ import annotations

import json
import socket
import ssl
import struct
import threading
import time
from typing import Any

from .base import BaseDriver, DriverError, TagError, decode_bytes  # noqa: F401
from . import register

CONNECT, CONNACK, PUBLISH, PUBACK = 0x10, 0x20, 0x30, 0x40
SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 0x82, 0x90, 0xC0, 0xD0, 0xE0


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n % 128
        n //= 128
        if n:
            byte |= 0x80
        out.append(byte)
        if not n:
            return bytes(out)


def _read_varint(read_one) -> int:
    multiplier, value = 1, 0
    for _ in range(4):
        byte = read_one()
        value += (byte & 0x7F) * multiplier
        if not byte & 0x80:
            return value
        multiplier *= 128
    raise DriverError("MQTT 报文长度字段异常")


def _topic_match(filt: str, topic: str) -> bool:
    """MQTT 主题过滤器匹配：+ 匹配一层，# 匹配剩余所有层。"""
    if filt == topic:
        return True
    f, t = filt.split("/"), topic.split("/")
    for i, part in enumerate(f):
        if part == "#":
            return True
        if i >= len(t):
            return False
        if part != "+" and part != t[i]:
            return False
    return len(f) == len(t)


def _json_path(payload: Any, path: str) -> Any:
    cur = payload
    for seg in [p for p in str(path).split(".") if p != ""]:
        if isinstance(cur, list):
            cur = cur[int(seg)]
        elif isinstance(cur, dict):
            cur = cur[seg]
        else:
            raise KeyError(seg)
    return cur


def _split_address(address: str) -> tuple[str, str, str]:
    """topic|json:a.b 或 topic|field  → (topic, 取数方式, 参数)"""
    raw = str(address or "").strip()
    if "|" not in raw:
        return raw, "", ""
    topic, _, expr = raw.partition("|")
    topic = topic.strip()
    if ":" in expr:
        kind, _, arg = expr.partition(":")
        return topic, kind.strip().lower(), arg.strip()
    return topic, "field", expr.strip()


class MqttDriver(BaseDriver):
    key = "mqtt"
    name = "MQTT 订阅"
    desc = "订阅 MQTT Broker 上的主题取数，支持 JSON 字段、通配符与 TLS；写值即向主题发布"
    fields = [
        {"key": "host", "label": "Broker 地址", "type": "text", "default": "127.0.0.1",
         "help": "IP 或域名，例如 192.168.1.10"},
        {"key": "port", "label": "端口", "type": "number", "default": 1883,
         "help": "明文 1883，TLS 常见 8883"},
        {"key": "tls", "label": "启用 TLS", "type": "select", "default": "0",
         "options": [{"value": "0", "label": "否（明文）"}, {"value": "1", "label": "是（SSL/TLS）"}],
         "help": "自签证书会跳过校验；正式环境建议用 CA 签发"},
        {"key": "client_id", "label": "客户端 ID", "type": "text", "default": "ne-view",
         "help": "同一 Broker 上不能重复，多台上位机请改不同名字"},
        {"key": "username", "label": "用户名", "type": "text", "default": "", "help": "没有就留空"},
        {"key": "password", "label": "密码", "type": "text", "default": "", "help": "没有就留空"},
        {"key": "topics", "label": "订阅主题", "type": "text", "default": "#",
         "help": "多个用逗号分隔，例如 车间/+/温度, 报警/#"},
        {"key": "qos", "label": "QoS", "type": "select", "default": "0",
         "options": [{"value": "0", "label": "0 最多一次"}, {"value": "1", "label": "1 至少一次"}]},
    ]
    address_hint = "主题，可带 |json:字段，如 车间/1#/数据|json:temp"
    addr_help = [
        {"value": "车间/1号线/温度", "label": "直接主题", "note": "载荷为数字、true/false 或字符串"},
        {"value": "车间/1号线/数据|json:temp", "label": "JSON 字段", "note": "载荷是 JSON，取 temp 字段"},
        {"value": "车间/1号线/数据|json:data.0.value", "label": "JSON 嵌套", "note": "支持 a.b 与数组下标"},
        {"value": "车间/+/温度", "label": "通配符订阅", "note": "+ 匹配一层，# 匹配剩余层"},
    ]
    addr_tips = [
        "点位地址填「主题」，不是 Broker 地址；主题区分大小写。",
        "同一主题下的 JSON 可以拆成多个点位，用 |json:字段 各取一个。",
        "写值会向该主题发布，QoS 跟随设备配置；部分 Broker 禁止客户端发布，会返回失败。",
        "断线后引擎会自动重连并重新订阅，期间点位质量显示为坏值。",
    ]

    def __init__(self, config: dict | None):
        super().__init__(config)
        self._sock: socket.socket | None = None
        self._rfile = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cache: dict[str, tuple[Any, float]] = {}   # topic -> (payload, ts)
        self._filters: list[str] = []
        self._pid = 0

    # ---------------------------------------------------------------- 连接
    def connect(self) -> None:
        host = str(self.cfg.get("host") or "").strip()
        if not host:
            raise DriverError("请填写 MQTT Broker 地址")
        port = int(self._num("port", 1883, int))
        use_tls = str(self.cfg.get("tls") or "0") in ("1", "true", "True", "是")
        try:
            sock = socket.create_connection((host, port), timeout=6)
        except OSError as exc:
            raise DriverError(f"连接 MQTT Broker 失败：{exc}") from exc
        if use_tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            try:
                sock = ctx.wrap_socket(sock, server_hostname=host)
            except ssl.SSLError as exc:
                sock.close()
                raise DriverError(f"TLS 握手失败：{exc}") from exc
        sock.settimeout(10)
        self._sock = sock
        self._rfile = sock.makefile("rb")
        self._stop.clear()
        self._connect_packet(host)
        self._subscribe()
        self._thread = threading.Thread(target=self._loop, name="mqtt-reader", daemon=True)
        self._thread.start()

    def _next_pid(self) -> int:
        self._pid = self._pid % 65535 + 1
        return self._pid

    def _send(self, data: bytes) -> None:
        if not self._sock:
            raise DriverError("MQTT 未连接")
        with self._lock:
            try:
                self._sock.sendall(data)
            except OSError as exc:
                raise DriverError(f"MQTT 发送失败：{exc}") from exc

    def _connect_packet(self, host: str) -> None:
        client_id = str(self.cfg.get("client_id") or "ne-view").strip() or "ne-view"
        username = str(self.cfg.get("username") or "")
        password = str(self.cfg.get("password") or "")
        keepalive = 60
        flags = 0x02                                   # clean session
        payload = struct.pack(">H", len(client_id.encode())) + client_id.encode()
        if username:
            flags |= 0x80
            payload += struct.pack(">H", len(username.encode())) + username.encode()
        if password:
            flags |= 0x40
            payload += struct.pack(">H", len(password.encode())) + password.encode()
        var = b"\x00\x04MQTT\x04" + bytes([flags]) + struct.pack(">H", keepalive) + payload
        self._send(bytes([CONNECT]) + _varint(len(var)) + var)
        head = self._read_packet_raw(timeout=8)
        if not head:
            raise DriverError("MQTT Broker 没有返回 CONNACK（检查地址/端口）")
        ptype, _qos, body = head
        if ptype != CONNACK:
            raise DriverError("MQTT 握手异常：未收到 CONNACK")
        if len(body) >= 2 and body[1] != 0:
            reason = {
                1: "协议版本不支持", 2: "客户端 ID 被拒绝", 3: "服务不可用",
                4: "用户名或密码错误", 5: "未授权",
            }.get(body[1], f"错误码 {body[1]}")
            raise DriverError(f"MQTT 连接被拒绝：{reason}")

    def _read_packet_raw(self, timeout: float = 10) -> tuple[int, int, bytes] | None:
        """读一个完整报文，返回 (类型, QoS, 载荷)。超时返回 None。"""
        sock = self._sock
        if not sock or not self._rfile:
            return None
        try:
            sock.settimeout(timeout)
            first = self._rfile.read(1)
            if not first:
                return None
            head = first[0]
            ptype, qos = head & 0xF0, (head & 0x06) >> 1
            length = _read_varint(lambda: self._rfile.read(1)[0])
            body = self._rfile.read(length) if length else b""
            return ptype, qos, body
        except socket.timeout:
            return None
        except (OSError, IndexError) as exc:
            raise DriverError(f"MQTT 连接中断：{exc}") from exc

    def _subscribe(self) -> None:
        topics = [t.strip() for t in str(self.cfg.get("topics") or "#").split(",") if t.strip()]
        if not topics:
            topics = ["#"]
        qos = 1 if str(self.cfg.get("qos") or "0") == "1" else 0
        var = struct.pack(">H", self._next_pid())
        for topic in topics:
            var += struct.pack(">H", len(topic.encode())) + topic.encode() + bytes([qos])
        self._send(bytes([SUBSCRIBE]) + _varint(len(var)) + var)
        self._filters = topics
        # 等 SUBACK，失败也要把错误说清楚（很多现场是 ACL 没开）
        deadline = time.time() + 6
        while time.time() < deadline:
            pkt = self._read_packet_raw(timeout=6)
            if not pkt:
                break
            if pkt[0] == SUBACK:
                if pkt[2] and pkt[2][-1] == 0x80:
                    raise DriverError("MQTT 订阅被拒绝（Broker ACL 不允许该主题）")
                return

    # ---------------------------------------------------------------- 收发循环
    def _loop(self) -> None:
        last_ping = time.time()
        while not self._stop.is_set():
            try:
                pkt = self._read_packet_raw(timeout=5)
            except DriverError:
                return
            if pkt:
                ptype, qos, body = pkt
                if ptype == PUBLISH:
                    self._on_publish(body, qos)
                elif ptype == PINGREQ:
                    try:
                        self._send(bytes([PINGRESP, 0]))
                    except DriverError:
                        return
            if time.time() - last_ping > 45:
                try:
                    self._send(bytes([PINGREQ, 0]))
                except DriverError:
                    return
                last_ping = time.time()

    def _on_publish(self, body: bytes, qos: int = 0) -> None:
        if len(body) < 2:
            return
        tlen = struct.unpack(">H", body[:2])[0]
        topic = body[2:2 + tlen].decode("utf-8", errors="ignore")
        pos = 2 + tlen
        packet_id = None
        if qos > 0 and len(body) >= pos + 2:
            packet_id = body[pos:pos + 2]
            pos += 2
        payload = body[pos:]
        with self._lock:
            self._cache[topic] = (payload, time.time())
        if qos == 1 and packet_id:
            try:
                self._send(bytes([PUBACK]) + _varint(2 + len(packet_id)) + packet_id)
            except DriverError:
                pass

    # ---------------------------------------------------------------- 读写
    def _resolve(self, tag: dict) -> tuple[str, str, str]:
        topic, kind, arg = _split_address(tag.get("address", ""))
        return topic, kind, arg

    def _lookup(self, topic: str) -> bytes | None:
        with self._lock:
            hit = self._cache.get(topic)
            if hit:
                return hit[0]
            # 点位写的是具体主题、订阅用的是通配符时，缓存里键就是具体主题，
            # 这里再按订阅过滤器兜一次（主题本身含通配符的写法也兼容）
            for filt in self._filters:
                if _topic_match(filt, topic):
                    for cached_topic, (payload, _ts) in self._cache.items():
                        if cached_topic == topic:
                            return payload
        return None

    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        if not self._sock:
            raise DriverError("MQTT 未连接")
        if self._thread and not self._thread.is_alive():
            raise DriverError("MQTT 订阅线程已退出（Broker 断线）")
        out: dict[int, Any] = {}
        for tag in tags:
            topic, kind, arg = self._resolve(tag)
            raw = self._lookup(topic)
            if raw is None:
                tag["_error"] = "尚未收到该主题的数据"
                continue
            try:
                out[tag["id"]] = self._decode(raw, tag, kind, arg)
            except Exception as exc:            # noqa: BLE001
                tag["_error"] = f"解析失败：{exc}"
        return out

    def _decode(self, raw: bytes, tag: dict, kind: str, arg: str) -> Any:
        text = raw.decode("utf-8", errors="ignore").strip()
        if kind == "json":
            data = json.loads(text)
            value = _json_path(data, arg)
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return self._scale(tag, value)
            return value
        dtype = (tag.get("data_type") or "auto").lower()
        if dtype == "bool":
            return text.strip().lower() in ("1", "true", "on", "yes", "是", "开")
        if dtype == "string":
            return text
        try:
            return self._scale(tag, float(text))
        except ValueError as exc:
            raise TagError(f"载荷不是数字：{text[:32]}") from exc

    def write_tag(self, tag: dict, value: Any) -> None:
        topic, _kind, _arg = self._resolve(tag)
        if not topic:
            raise DriverError("该点位没有配置主题，无法发布")
        dtype = (tag.get("data_type") or "auto").lower()
        if dtype == "bool":
            payload = b"true" if bool(value) else b"false"
        elif dtype == "string":
            payload = str(value).encode()
        else:
            try:
                raw = float(value) * 1.0
            except (TypeError, ValueError) as exc:
                raise DriverError(f"写入值不是数字：{value}") from exc
            # 去掉多余的 .0，现场网关更喜欢 12 而不是 12.0
            payload = (str(int(raw)) if raw == int(raw) else str(raw)).encode()
        qos = 1 if str(self.cfg.get("qos") or "0") == "1" else 0
        var = struct.pack(">H", len(topic.encode())) + topic.encode()
        if qos:
            var += struct.pack(">H", self._next_pid())
        var += payload
        self._send(bytes([PUBLISH | (qos << 1)]) + _varint(len(var)) + var)

    def close(self) -> None:
        self._stop.set()
        try:
            if self._sock:
                with self._lock:
                    self._sock.sendall(bytes([DISCONNECT, 0]))
        except Exception:                       # noqa: BLE001
            pass
        try:
            if self._sock:
                self._sock.close()
        except Exception:                       # noqa: BLE001
            pass
        self._sock = None
        self._rfile = None


register(MqttDriver)