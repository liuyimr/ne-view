"""驱动自检：在本机拉起 Modbus TCP 服务端和 S7 服务端，真连真读，验证解码链路。

    python selftest.py

现场部署后也可以用它在没有真设备时排查是"网络问题"还是"点位配置问题"。
"""
from __future__ import annotations

import os
import socket
import struct
import sys
import threading
import time

# 便携版 Python（runtime\python.exe）以 ._pth 隔离方式启动，需要显式补当前目录
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from app.drivers import create_driver
from app.drivers.addr import normalize_siemens, parse_mitsubishi, parse_modbus, parse_siemens
from app.drivers.simulator import parse_spec


def check_addr() -> None:
    print("[1/8] 地址解析")
    assert parse_modbus("40001") == (3, 0)
    assert parse_modbus("40100") == (3, 99)
    assert parse_modbus("30001") == (4, 0)
    assert parse_modbus("10001") == (2, 0)
    assert parse_modbus("00001") == (1, 0)
    assert parse_modbus("HR10") == (3, 10)
    assert parse_modbus("IR5") == (4, 5)
    assert parse_modbus("C3") == (1, 3)
    assert parse_modbus("20") == (3, 20)
    assert parse_siemens("DB1.DBD0")["width_hint"] == 32
    assert parse_siemens("DB1.DBX4.3")["bit"] == 3
    assert parse_siemens("MW10")["area"] == "MK"
    assert parse_siemens("Q0.0")["area"] == "PA"
    assert parse_siemens("I0.1")["area"] == "PE"
    # S7-200 SMART 的 V 区（协议里就是 DB1）
    assert parse_siemens("VB100") == {"area": "DB", "db": 1, "start": 100, "bit": None, "width_hint": 8}
    assert parse_siemens("VW100")["width_hint"] == 16
    assert parse_siemens("VD100")["width_hint"] == 32
    assert parse_siemens("V100")["width_hint"] == 8
    assert parse_siemens("V40.3")["bit"] == 3 and parse_siemens("V40.3")["area"] == "DB"
    assert normalize_siemens("vw100") == "DB1.DBW100"
    assert normalize_siemens("v40.3") == "DB1.DBX40.3"
    assert normalize_siemens("MW10") == "MW10"
    try:
        parse_siemens("VW100.3")
    except Exception:
        pass
    else:
        raise AssertionError("VW 带位号应当报错")
    dev, num, is_bit = parse_mitsubishi("D100")
    assert (dev, num, is_bit) == ("D100"[:1], "100", False)
    assert parse_mitsubishi("M100")[2] is True
    assert parse_mitsubishi("X1A")[1] == "1A"
    assert parse_spec("sine(68,14,120)") == ("sine", [68.0, 14.0, 120.0])
    for bad in ("40001", "unknown(1)", "random(a,b)"):
        try:
            parse_spec(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("无效模拟地址必须报错：" + bad)
    print("      地址解析全部通过")


def check_modbus() -> None:
    print("[2/8] Modbus TCP 真实通讯")
    from pymodbus.datastore import (ModbusDeviceContext, ModbusSequentialDataBlock,
                                    ModbusServerContext)
    from pymodbus.server import StartTcpServer

    regs = [0] * 200
    regs[0:4] = [100, 200, 300, 400]               # 0~3 号寄存器
    regs[10:12] = [0x4461, 0x0000]                 # 899.0 的浮点（大端）
    float_bytes = struct.pack(">f", 12.5)
    regs[20:22] = [int.from_bytes(float_bytes[0:2], "big"), int.from_bytes(float_bytes[2:4], "big")]
    hr = ModbusSequentialDataBlock(1, regs)
    coils = [0] * 200
    coils[5] = 1
    co = ModbusSequentialDataBlock(1, coils)
    device = ModbusDeviceContext(hr=hr, co=co, ir=hr)
    context = ModbusServerContext(devices=device, single=True)

    srv = threading.Thread(
        target=StartTcpServer, kwargs={"context": context, "address": ("127.0.0.1", 15020)},
        daemon=True)
    srv.start()
    time.sleep(1.2)

    driver = create_driver("modbus_tcp", {"host": "127.0.0.1", "port": 15020, "unit": 1, "timeout": 2})
    driver.connect()
    tags = [
        {"id": 1, "address": "40001", "data_type": "uint16", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 2, "address": "40002", "data_type": "int16", "scale": 0.1, "offset": 0, "decimals": 1},
        {"id": 3, "address": "40021", "data_type": "float32", "scale": 1, "offset": 0, "decimals": 2},
        {"id": 4, "address": "00006", "data_type": "bool", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 5, "address": "HR10", "data_type": "uint16", "scale": 1, "offset": 0, "decimals": 0},
    ]
    values = driver.read_tags(tags)
    print("      读出：", values)
    assert values[1] == 100, values
    assert abs(values[2] - 20.0) < 1e-6, values
    assert abs(values[3] - 12.5) < 1e-6, values
    assert values[4] is True, values
    driver.close()
    print("      Modbus 读写链路正常")


def check_siemens() -> None:
    print("[3/8] 西门子 S7 真实通讯（本机 S7 服务端）")
    try:
        import snap7
        from snap7.type import SrvArea
    except Exception as exc:                # noqa: BLE001
        print("      snap7 不可用，跳过：", exc)
        return

    area_db1 = bytearray(256)
    struct.pack_into(">f", area_db1, 0, 123.75)
    struct.pack_into(">h", area_db1, 4, -4321)
    area_db1[8] = 0b0000_0100               # DB1.DBX8.2 = 1
    struct.pack_into(">f", area_db1, 20, 45.5)
    struct.pack_into(">h", area_db1, 24, 256)
    area_db1[30] = 0b0000_0001              # DB1.DBX30.0 = 1
    struct.pack_into(">h", area_db1, 60, 999)   # 与上面相隔较远，应另起一块
    area_m = bytearray(128)
    struct.pack_into(">h", area_m, 10, 777)

    server = snap7.Server()
    server.create()
    server.register_area(SrvArea.DB, 1, area_db1)
    server.register_area(SrvArea.MK, 0, area_m)
    server.start(tcp_port=11102)
    time.sleep(0.8)

    driver = create_driver("siemens_s7", {"host": "127.0.0.1", "rack": 0, "slot": 1, "port": 11102})
    driver.connect()

    calls = {"n": 0}
    _orig_read = driver.client.read_area

    def _counted(*args, **kwargs):
        calls["n"] += 1
        return _orig_read(*args, **kwargs)

    driver.client.read_area = _counted

    tags = [
        {"id": 1, "address": "DB1.DBD0", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 2},
        {"id": 2, "address": "DB1.DBW4", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 3, "address": "DB1.DBX8.2", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 4, "address": "MW10", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 5, "address": "DB1.DBD20", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 1},
        {"id": 6, "address": "DB1.DBW24", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 7, "address": "DB1.DBX30.0", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 8, "address": "DB1.DBW60", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 9, "address": "DB9.DBW0", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},  # 不存在的 DB
    ]
    values = driver.read_tags(tags)
    print("      读出：", {k: v for k, v in values.items()})
    print(f"      9 个点位共 {calls['n']} 次读请求（逐点读需要 9 次）")
    assert abs(values[1] - 123.75) < 1e-6, values
    assert values[2] == -4321, values
    assert values[3] is True, values
    assert values[4] == 777, values
    assert abs(values[5] - 45.5) < 1e-6, values
    assert values[6] == 256, values
    assert values[7] is True, values
    assert values[8] == 999, values
    assert 9 not in values, "不存在的 DB 不应返回值"
    assert tags[8].get("_error"), "坏点位应带错误信息"
    assert calls["n"] <= 6, f"连续块合并未生效，实际读了 {calls['n']} 次"
    driver.close()
    server.stop()
    server.destroy()
    print("      S7 读写链路正常（含连续块合并）")


def check_omron() -> None:
    print("[4/8] 欧姆龙 FINS 真实通讯（本机 FINS/TCP 服务端）")
    import socket

    mem = {0x82: bytearray(4096), 0xB0: bytearray(1024), 0xB1: bytearray(1024)}
    struct.pack_into(">H", mem[0x82], 200, 1234)          # D100 = 1234
    struct.pack_into(">H", mem[0x82], 202, 5678)          # D101 = 5678
    fl = struct.pack(">f", 3.5)                           # D200 REAL：低字在前
    mem[0x82][400:402] = fl[2:4]
    mem[0x82][402:404] = fl[0:2]
    mem[0x82][10] |= 0b0000_0100                          # D5.2 = 1
    struct.pack_into(">H", mem[0xB1], 2, 4321)            # W1 = 4321

    def recv_exact(conn, n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def handle(conn):
        try:
            while True:
                head = recv_exact(conn, 8)
                if not head:
                    return
                body = recv_exact(conn, int.from_bytes(head[4:8], "big"))
                cmd = int.from_bytes(body[:4], "big")
                if cmd == 0:                              # 节点地址请求
                    payload = struct.pack(">III", 1, 0, 1)
                elif cmd == 2:                            # FINS 帧
                    fins = body[4:]
                    mrc, src = fins[10], fins[11]
                    area, addr, bit, count = struct.unpack(">BHBH", fins[12:18])
                    buf = mem.get(area)
                    code, data = b"\x11\x02", b""
                    if buf is not None:
                        code = b"\x00\x00"
                        if mrc == 1 and src == 1:         # 读
                            if bit:
                                data = bytes(0x01 if buf[addr * 2] & (1 << bit) else 0x00
                                             for _ in range(count))
                            else:
                                data = bytes(buf[addr * 2: addr * 2 + count * 2])
                        elif mrc == 1 and src == 2:       # 写
                            payload_data = fins[18:]
                            if bit:
                                for i in range(count):
                                    if payload_data[i]:
                                        buf[addr * 2] |= (1 << bit)
                                    else:
                                        buf[addr * 2] &= ~(1 << bit)
                            else:
                                buf[addr * 2: addr * 2 + count * 2] = payload_data
                    fins_resp = bytes([0xC0, 0x00, 0x02, 0, 0, 0, 0, 1, 0, fins[9], 1, src]) + code + data
                    payload = struct.pack(">I", 3) + fins_resp
                else:
                    return
                conn.sendall(b"FINS" + struct.pack(">I", len(payload)) + payload)
        finally:
            conn.close()

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 19600))
    srv.listen(4)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    time.sleep(0.3)

    driver = create_driver("omron_fins", {"host": "127.0.0.1", "port": 19600, "timeout": 2})
    driver.connect()
    tags = [
        {"id": 1, "address": "D100", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 2, "address": "D101", "data_type": "uint16", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 3, "address": "D200", "data_type": "float32", "scale": 1, "offset": 0, "decimals": 2},
        {"id": 4, "address": "D5.2", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 5, "address": "W1", "data_type": "uint16", "scale": 1, "offset": 0, "decimals": 0},
    ]
    values = driver.read_tags(tags)
    print("      读出：", values)
    assert values[1] == 1234, values
    assert values[2] == 5678, values
    assert abs(values[3] - 3.5) < 1e-6, values
    assert values[4] is True, values
    assert values[5] == 4321, values

    driver.write_tag(tags[1], 1111)
    driver.write_tag({"id": 9, "address": "D5.3", "data_type": "bool"}, True)
    again = driver.read_tags(tags)
    assert again[2] == 1111, again
    assert struct.unpack_from(">H", mem[0x82], 202)[0] == 1111
    assert mem[0x82][10] & 0b0000_1000, "位写入未生效"
    driver.close()
    srv.close()
    print("      FINS 读写链路正常")


def check_mitsubishi_cfg() -> None:
    """三菱 MC 3E 二进制帧端到端：本机假 PLC，验证批量合并、位读写、32 位字序。"""
    print("[7/8] 三菱 MC 3E 帧真实通讯（本机 MC 二进制服务端）")
    DEV_D, DEV_M = 0xA8, 0x90
    mem = {DEV_D: [0] * 2048, DEV_M: [0] * 2048}
    mem[DEV_D][100] = 1234                                  # D100
    mem[DEV_D][101] = 5678                                  # D101
    fl = struct.pack(">f", 3.5)                             # D200 REAL（低字在前）
    mem[DEV_D][200] = int.from_bytes(fl[2:4], "big")
    mem[DEV_D][201] = int.from_bytes(fl[0:2], "big")
    mem[DEV_M][10] = 1                                      # M10 = ON

    stats = {"words": 0, "bits": 0}

    def recv_exact(conn, n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def handle(conn):
        # 3E 二进制帧：subheader(2,大端) | 网络号 | PC号 | 目标模块IO(2) | 站号 | 数据长(2) | 定时器(2) | 命令(2) | 子命令(2) | 软元件(4) | 点数(2)
        # pymcprotocol 除 subheader 外全部小端，数据长为「定时器起到末尾」的字节数。
        try:
            while True:
                head = recv_exact(conn, 9)
                if not head:
                    return
                if head[:2] != b"\x50\x00":                 # 只处理 3E 二进制请求
                    return
                length = struct.unpack("<H", head[7:9])[0]
                rest = recv_exact(conn, length)
                if rest is None:
                    return
                cmd, sub = struct.unpack("<HH", rest[2:6])
                code = rest[9]
                addr = int.from_bytes(rest[6:9], "little")
                count = struct.unpack("<H", rest[10:12])[0]
                data = b""
                end = b"\x00\x00"
                table = mem.get(code)
                if table is None:
                    end = b"\x59\xc0"                       # 软元件不存在
                elif cmd == 0x0401 and sub == 0x0000:       # 批量读字
                    stats["words"] += 1
                    data = b"".join(struct.pack("<H", table[addr + i]) for i in range(count))
                elif cmd == 0x0401 and sub == 0x0001:       # 批量读位
                    stats["bits"] += 1
                    packs = bytearray()
                    for i in range(0, count, 2):
                        b0 = 0x10 if table[addr + i] & 1 else 0
                        b1 = 0x01 if (i + 1 < count and table[addr + i + 1] & 1) else 0
                        packs.append(b0 | b1)
                    data = bytes(packs)
                elif cmd == 0x1401 and sub == 0x0000:       # 批量写字
                    payload = rest[12:12 + count * 2]
                    for i in range(count):
                        table[addr + i] = struct.unpack("<H", payload[i * 2:i * 2 + 2])[0]
                elif cmd == 0x1401 and sub == 0x0001:       # 批量写位
                    payload = rest[12:12 + (count + 1) // 2]
                    for i in range(count):
                        byte = payload[i // 2]
                        table[addr + i] = 1 if (byte & (0x10 if i % 2 == 0 else 0x01)) else 0
                else:
                    end = b"\x01\xc0"                       # 命令不支持
                body = b"\xd0\x00" + head[2:7] + struct.pack("<H", len(data) + 2) + end + data
                conn.sendall(body)
        finally:
            conn.close()

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 6000))
    srv.listen(4)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    time.sleep(0.3)

    driver = create_driver("mitsubishi_mc", {"host": "127.0.0.1", "port": 6000, "frame": "3E"})
    driver.connect()
    tags = [
        {"id": 1, "address": "D100", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 2, "address": "D101", "data_type": "uint16", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 3, "address": "D200", "data_type": "float32", "scale": 1, "offset": 0, "decimals": 2},
        {"id": 4, "address": "M10", "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
    ]
    values = driver.read_tags(tags)
    print("      读出：", values, " 请求次数：", stats)
    assert values[1] == 1234, values
    assert values[2] == 5678, values
    assert abs(values[3] - 3.5) < 1e-6, values
    assert values[4] is True, values
    assert stats["words"] <= 2, f"连续地址未合并，字读请求 {stats['words']} 次"
    assert stats["bits"] == 1, stats

    driver.write_tag(tags[1], 1111)
    driver.write_tag({"id": 9, "address": "M20", "data_type": "bool"}, True)
    assert mem[DEV_D][101] == 1111, mem[DEV_D][101]
    assert mem[DEV_M][20] == 1
    back = driver.read_tags([
        {"id": 1, "address": "D100", "data_type": "auto"},
        {"id": 2, "address": "D101", "data_type": "uint16"},
        {"id": 10, "address": "M20", "data_type": "bool"},
    ])
    assert back[1] == 1234 and back[2] == 1111 and back[10] is True, back
    driver.close()
    srv.close()
    print("      三菱 MC 读写链路正常（含批量合并、位软元件、REAL 字序）")


def check_opcua() -> None:
    print("[5/8] OPC UA 真实通讯（本机 OPC UA 服务端）")
    from asyncua import ua
    from asyncua.sync import Server

    srv = Server()
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    endpoint = f"opc.tcp://127.0.0.1:{port}/ned/"
    srv.set_endpoint(endpoint)
    srv.set_server_name("NE_VIEW selftest")
    idx = srv.register_namespace("http://ne-view.local/demo")
    grp = srv.nodes.objects.add_object(idx, "Demo")
    temp = grp.add_variable(idx, "温度", 25.5, ua.VariantType.Float)
    run = grp.add_variable(idx, "运行", True, ua.VariantType.Boolean)
    cnt = grp.add_variable(idx, "计数", 7, ua.VariantType.Int16)
    for node in (temp, run, cnt):
        node.set_writable()
    srv.start()
    time.sleep(0.5)

    driver = create_driver("opcua", {"endpoint": endpoint, "timeout": 4})
    driver.connect()
    tags = [
        {"id": 1, "address": temp.nodeid.to_string(), "data_type": "auto", "scale": 1, "offset": 0, "decimals": 2},
        {"id": 2, "address": run.nodeid.to_string(), "data_type": "bool", "scale": 1, "offset": 0, "decimals": 0},
        {"id": 3, "address": cnt.nodeid.to_string(), "data_type": "auto", "scale": 1, "offset": 0, "decimals": 0},
    ]
    print("      节点：", [t["address"] for t in tags])
    values = driver.read_tags(tags)
    print("      读出：", values)
    assert abs(values[1] - 25.5) < 1e-6, values
    assert values[2] is True, values
    assert values[3] == 7, values

    driver.write_tag(tags[0], 66.5)
    driver.write_tag(tags[1], False)
    driver.write_tag(tags[2], 123)
    time.sleep(0.2)
    again = driver.read_tags(tags)
    assert abs(again[1] - 66.5) < 1e-6, again
    assert again[2] is False, again
    assert again[3] == 123, again
    assert cnt.read_value() == 123

    driver.close()
    srv.stop()
    print("      OPC UA 读写链路正常")


def check_mqtt() -> None:
    """用纯标准库拉起最小 MQTT 3.1.1 Broker，验证订阅、JSON 取字段与发布写值。"""
    print("[6/8] MQTT 真实通讯（本机最小 Broker）")
    from app.drivers.mqtt import _topic_match, _varint

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(10)
    port = srv.getsockname()[1]
    received: list[tuple[str, bytes]] = []
    published = threading.Event()
    subscribed = threading.Event()
    errors: list[Exception] = []

    def exact(conn: socket.socket, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            chunk = conn.recv(size - len(data))
            if not chunk:
                raise ConnectionError("MQTT 客户端提前断开")
            data.extend(chunk)
        return bytes(data)

    def packet(conn: socket.socket) -> tuple[int, bytes]:
        head = exact(conn, 1)[0]
        multiplier, length = 1, 0
        while True:
            byte = exact(conn, 1)[0]
            length += (byte & 127) * multiplier
            if not byte & 128:
                break
            multiplier *= 128
        return head, exact(conn, length)

    def publish(conn: socket.socket, topic: str, payload: bytes) -> None:
        raw = topic.encode()
        body = struct.pack(">H", len(raw)) + raw + payload
        conn.sendall(bytes([0x30]) + _varint(len(body)) + body)

    def serve() -> None:
        try:
            conn, _ = srv.accept()
            conn.settimeout(10)
            with conn:
                while True:
                    head, body = packet(conn)
                    ptype = head & 0xF0
                    if ptype == 0x10:               # CONNECT
                        conn.sendall(b"\x20\x02\x00\x00")
                    elif ptype == 0x80:             # SUBSCRIBE
                        conn.sendall(b"\x90\x03" + body[:2] + b"\x00")
                        publish(conn, "line/1/data", b'{"temp":42.5,"ok":true}')
                        publish(conn, "line/1/count", b"123")
                        subscribed.set()
                    elif ptype == 0x30:             # PUBLISH（QoS 0）
                        size = struct.unpack(">H", body[:2])[0]
                        received.append((body[2:2 + size].decode(), body[2 + size:]))
                        published.set()
                    elif ptype == 0xC0:             # PINGREQ
                        conn.sendall(b"\xd0\x00")
                    elif ptype == 0xE0:             # DISCONNECT
                        return
        except (OSError, ConnectionError) as exc:
            if not published.is_set():
                errors.append(exc)

    threading.Thread(target=serve, name="mqtt-selftest-broker", daemon=True).start()
    driver = create_driver("mqtt", {"host": "127.0.0.1", "port": port,
                                    "client_id": "ne-selftest", "topics": "#", "qos": 0})
    try:
        driver.connect()
        assert subscribed.wait(3), "MQTT 未完成订阅"
        tags = [
            {"id": 1, "address": "line/1/data|json:temp", "data_type": "auto", "scale": 1, "offset": 0},
            {"id": 2, "address": "line/1/count", "data_type": "int16", "scale": 1, "offset": 0},
            {"id": 3, "address": "line/1/data|json:ok", "data_type": "bool", "scale": 1, "offset": 0},
        ]
        deadline = time.time() + 3
        values = {}
        while time.time() < deadline:
            values = driver.read_tags(tags)
            if len(values) == 3:
                break
            time.sleep(0.1)
        print("      读出：", values)
        assert abs(values.get(1, 0) - 42.5) < 1e-6, values
        assert values.get(2) == 123 and values.get(3) is True, values
        driver.write_tag(tags[1], 456)
        assert published.wait(3), "MQTT 写值未发布到 Broker"
        assert ("line/1/count", b"456") in received, received
        assert _topic_match("line/+/count", "line/1/count")
        assert _topic_match("line/#", "line/1/data")
        assert not errors, errors
        print("      MQTT 订阅、通配符、JSON 字段与发布写值正常")
    finally:
        driver.close()
        srv.close()


if __name__ == "__main__":
    check_addr()
    check_modbus()
    check_siemens()
    check_omron()
    check_opcua()
    check_mqtt()
    check_mitsubishi_cfg()
    print("\n全部自检完成 ✅", flush=True)
    os._exit(0)