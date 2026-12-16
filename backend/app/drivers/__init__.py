"""驱动注册表。新增设备类型 = 写一个模块 + 在这里注册一行。"""
from __future__ import annotations

from .base import BaseDriver, DriverError, TagError, TYPE_OPTIONS, decode_bytes, encode_bytes

_registry: dict[str, type[BaseDriver]] = {}


def register(cls: type[BaseDriver]) -> type[BaseDriver]:
    _registry[cls.key] = cls
    return cls


from .modbus import ModbusRtuDriver, ModbusTcpDriver        # noqa: E402
from .siemens import SiemensS7Driver                        # noqa: E402
from .mitsubishi import MitsubishiMcDriver                  # noqa: E402
from .omron import OmronFinsDriver                          # noqa: E402
from .opcua import OpcUaDriver                              # noqa: E402
from .mqtt import MqttDriver                                # noqa: E402
from .simulator import SimulatorDriver                      # noqa: E402

for _cls in (ModbusTcpDriver, ModbusRtuDriver, SiemensS7Driver, MitsubishiMcDriver,
             OmronFinsDriver, OpcUaDriver, MqttDriver, SimulatorDriver):
    register(_cls)


def create_driver(key: str, config: dict | None) -> BaseDriver:
    cls = _registry.get(key)
    if not cls:
        raise DriverError(f"未知驱动：{key}")
    return cls(config)


def driver_meta() -> list[dict]:
    return [
        {
            "key": cls.key,
            "name": cls.name,
            "desc": cls.desc,
            "fields": cls.fields,
            "address_hint": cls.address_hint,
            "addr_help": cls.addr_help,
            "addr_tips": cls.addr_tips,
        }
        for cls in _registry.values()
    ]


__all__ = [
    "BaseDriver", "DriverError", "TagError", "TYPE_OPTIONS",
    "create_driver", "driver_meta", "decode_bytes", "encode_bytes",
]