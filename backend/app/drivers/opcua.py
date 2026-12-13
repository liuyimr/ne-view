"""OPC UA 驱动：走标准 opc.tcp 协议，不做安全策略（None），适合内网 PLC / 网关。

依赖 asyncua 的同步封装，读写按 NodeId 直接定位变量节点。
地址写法：ns=2;s=通道1.设备1.温度 / ns=3;i=1001 / 省略 ns= 时按 ns=2;s= 处理。
"""
from __future__ import annotations

from typing import Any

from asyncua import Client as _AsyncClient
from asyncua import ua
from asyncua.sync import Client

from .base import BaseDriver, DriverError, TagError

# 常见可写数值类型
_NUMERIC = {
    ua.VariantType.Byte, ua.VariantType.SByte,
    ua.VariantType.Int16, ua.VariantType.UInt16,
    ua.VariantType.Int32, ua.VariantType.UInt32,
    ua.VariantType.Int64, ua.VariantType.UInt64,
}


def normalize_node_id(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        raise TagError("OPC UA 地址不能为空")
    if s.lower().startswith("ns="):
        return s
    if s.lower().startswith(("i=", "s=", "g=", "b=")):
        return "ns=2;" + s
    return "ns=2;s=" + s


class OpcUaDriver(BaseDriver):
    key = "opcua"
    name = "OPC UA"
    desc = "标准 OPC UA（opc.tcp），无需安全策略；西门子 1200/1500、CODESYS、网关设备通用"
    address_hint = "ns=2;s=通道1.设备1.温度 ｜ ns=3;i=1001 ｜ 省略 ns= 时按 ns=2;s= 处理"
    addr_help = [
        {"value": "ns=2;s=通道1.设备1.温度", "label": "字符串节点（最常用）", "note": "从 UaExpert 复制 NodeId，原样粘贴"},
        {"value": "ns=3;i=1001", "label": "数字节点", "note": "i= 后面是节点编号，常见于 PLC 映射区"},
        {"value": "i=2258", "label": "省略命名空间", "note": "不写 ns= 时按 ns=0 处理标准节点；自定义节点建议写全"},
        {"value": "ns=2;s=DB1.Temp", "label": "西门子 OPC UA 服务器", "note": "S7-1500 内置服务器常用 DB 名.变量名"},
    ]
    addr_tips = [
        "地址直接从 UaExpert / KEPServer 里右键 Copy NodeId 得到，粘贴进来即可，不要手写命名空间序号。",
        "本驱动使用安全策略 None（无加密），服务器端需允许匿名或允许无签名连接；要加密后续可扩展。",
        "变量类型由服务器决定：数组节点请单独建点或先在服务器侧拆开，本驱动只读单个标量。",
        "连不上先确认 opc.tcp://IP:4840 端口通、服务器允许匿名、以及是否要点「信任证书」。",
    ]
    fields = [
        {"key": "endpoint", "label": "端点地址", "type": "text",
         "default": "opc.tcp://192.168.0.10:4840", "required": True},
        {"key": "user", "label": "用户名（可空）", "type": "text", "default": ""},
        {"key": "password", "label": "密码（可空）", "type": "password", "default": ""},
        {"key": "timeout", "label": "超时（秒）", "type": "number", "default": 4},
    ]

    def __init__(self, config: dict | None):
        super().__init__(config)
        self.client: Client | None = None
        self.endpoint = ""
        self._nodes: dict[str, Any] = {}

    # ---------------------------------------------------------- 连接
    def connect(self) -> None:
        self.endpoint = str(self.cfg.get("endpoint") or "").strip()
        if not self.endpoint:
            raise DriverError("未填写 OPC UA 端点地址")
        if not self.endpoint.startswith("opc.tcp://"):
            self.endpoint = "opc.tcp://" + self.endpoint
        timeout = float(self._num("timeout", 4, float))
        try:
            client = Client(url=self.endpoint, timeout=timeout)
            user = str(self.cfg.get("user") or "").strip()
            if user:
                client.set_user(user)
                client.set_password(str(self.cfg.get("password") or ""))
            client.connect()
        except Exception as exc:                                  # noqa: BLE001
            raise DriverError(f"连接 {self.endpoint} 失败：{exc}") from exc
        self.client = client
        self._nodes.clear()

    def close(self) -> None:
        self._nodes.clear()
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:                                 # noqa: BLE001
                pass
            self.client = None

    # ---------------------------------------------------------- 工具
    def _node(self, address: str):
        if self.client is None:
            raise DriverError("OPC UA 未连接")
        key = normalize_node_id(address)
        node = self._nodes.get(key)
        if node is None:
            node = self.client.get_node(key)
            self._nodes[key] = node
        return node

    @staticmethod
    def _first(value: Any) -> Any:
        if isinstance(value, (list, tuple)) and len(value) == 1:
            return value[0]
        return value

    # ---------------------------------------------------------- 读
    def _read_one(self, tag: dict) -> Any:
        address = tag.get("address", "")
        try:
            raw = self._first(self._node(address).read_value())
        except ua.UaError as exc:
            raise TagError(f"{address} 读取失败：{exc}") from exc
        if raw is None:
            raise TagError(f"{address} 为空值")
        if isinstance(raw, (list, tuple)):
            raise TagError(f"{address} 是数组，建议单独建点或改在 PLC 侧拆开")
        dtype = tag.get("data_type") or "auto"
        if dtype == "bool":
            return bool(raw)
        if dtype == "string":
            return str(raw)
        if isinstance(raw, bool):
            return raw
        try:
            return float(raw)
        except (TypeError, ValueError) as exc:
            raise TagError(f"{address} 不是数值：{raw!r}") from exc

    def read_tags(self, tags: list[dict]) -> dict[int, Any]:
        out: dict[int, Any] = {}
        for tag in tags:
            try:
                value = self._read_one(tag)
            except TagError as exc:
                tag["_error"] = str(exc)
                continue
            except (ConnectionError, OSError, ua.UaError) as exc:
                raise DriverError(f"OPC UA 通讯中断：{exc}") from exc
            out[tag["id"]] = self._scale(tag, value)
        return out

    # ---------------------------------------------------------- 写
    def write_tag(self, tag: dict, value: Any) -> None:
        address = tag.get("address", "")
        node = self._node(address)
        try:
            vtype = node.read_data_type_as_variant_type()
        except ua.UaError as exc:
            raise TagError(f"{address} 读取数据类型失败：{exc}") from exc

        try:
            if vtype == ua.VariantType.Boolean:
                payload: Any = bool(value) if not isinstance(value, str) else value not in ("0", "false", "False")
            elif vtype in (ua.VariantType.Float, ua.VariantType.Double):
                payload = float(value)
            elif vtype in _NUMERIC:
                payload = int(round(float(value)))
            elif vtype == ua.VariantType.String:
                payload = str(value)
            else:
                payload = value
            node.write_value(payload, vtype)
        except ua.UaError as exc:
            raise TagError(f"{address} 写入失败：{exc}") from exc
        except (TypeError, ValueError) as exc:
            raise TagError(f"{address} 写入值不合法：{value!r}") from exc
        except (ConnectionError, OSError) as exc:
            raise DriverError(f"OPC UA 通讯中断：{exc}") from exc