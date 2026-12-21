"""采集引擎：每台设备一个线程，负责连接、轮询、断线重连、报警判定与历史入库。"""
from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any

from . import calc, db, notify
from .drivers import DriverError, create_driver

ALARM_LEVELS = {"hihi": "高高限", "high": "高限", "low": "低限", "lolo": "低低限"}
# 报警优先级：1 最高（高高限 / 低低限），2 高限，3 低限
ALARM_PRIORITY = {"hihi": 1, "lolo": 1, "high": 2, "low": 3}
RETRY_SECONDS = 5.0


def _device_name(device_id: Any) -> str:
    try:
        row = db.one("SELECT name FROM devices WHERE id=?", (int(device_id),))
    except (TypeError, ValueError):
        return ""
    return (row or {}).get("name") or ""


def _notify_item(tag: dict, alarm: dict) -> dict:
    """报警（或恢复）事件的推送载荷。"""
    return {
        "id": alarm.get("id"),
        "tag_id": tag.get("id"),
        "tag_name": tag.get("name") or "",
        "device_name": _device_name(tag.get("device_id")),
        "level": alarm.get("level") or "",
        "value": alarm.get("value"),
        "unit": tag.get("unit") or "",
        "ts": alarm.get("ts") or int(time.time()),
    }


class Runtime:
    """全局运行态：所有线程共享，WebSocket / API 从这里取快照。"""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.values: dict[int, dict] = {}
        self.devices: dict[int, dict] = {}
        self.alarms: dict[int, dict] = {}
        # 报警延时用：tag_id -> (level, 首次越限时间)；连续满足 delay 秒才真正报警
        self.alarm_pending: dict[int, tuple[str, float]] = {}
        self.stats: dict[int, dict] = {}
        self.workers: dict[int, "DeviceWorker"] = {}
        self.started = False
        self.history_q: queue.Queue = queue.Queue(maxsize=20000)
        self._hist_last: dict[int, tuple[float, Any]] = {}
        self.record_interval = 5.0
        # 计算点位（kind='virtual'）：按依赖拓扑序求值，结果照样进 values / 报警 / 历史
        self.calc_rows: list[dict] = []
        self.calc_errors: dict[int, str] = {}
        self.calc_index: dict[str, dict] = {"by_name": {}, "by_device": {}}
        self.calc_devices: dict[str, int] = {}
        self._calc_wake = threading.Event()

    # ---------------------------------------------------------- 生命周期
    def start(self) -> None:
        if self.started:
            return
        self.started = True
        try:
            self.record_interval = max(1.0, float(db.get_setting("record_interval", "5") or 5))
        except ValueError:
            self.record_interval = 5.0
        threading.Thread(target=self._history_writer, name="history-writer", daemon=True).start()
        threading.Thread(target=self._housekeeper, name="housekeeper", daemon=True).start()
        self.reload_calc()
        threading.Thread(target=self._calc_loop, name="calc-loop", daemon=True).start()
        notify.start()
        for dev in db.query("SELECT * FROM devices"):
            self.reload_device(dev["id"])

    def stop(self) -> None:
        for worker in list(self.workers.values()):
            worker.stop()
        self.workers.clear()

    def reload_device(self, device_id: int) -> None:
        old = self.workers.pop(device_id, None)
        if old:
            old.stop()
            old.join(timeout=3)
        dev = db.one("SELECT * FROM devices WHERE id=?", (device_id,))
        with self.lock:
            if not dev:
                self.devices.pop(device_id, None)
                self.stats.pop(device_id, None)
                return
            self.devices[device_id] = {
                "id": device_id,
                # 刚加完还没连上时是「连接中」，停用的设备是「已停用」，
                # 只有线程真正退出才是「离线」，避免和通讯失败混在一起
                "status": "connecting" if dev["enabled"] else "disabled",
                "error": "",
                "last_ok": 0,
                "points": 0,
            }
            # 诊断统计：进程重启后重新计数，页面会显示「本次运行」区间
            st = self.stats.setdefault(device_id, {})
            st.update({
                "latency": st.get("latency"),
                "reads": int(st.get("reads", 0)),
                "errors": int(st.get("errors", 0)),
                "latency_max": int(st.get("latency_max", 0)),
                "latency_avg": float(st.get("latency_avg", 0)),
                "last_cycle": int(st.get("last_cycle", 0)),
                "last_error": st.get("last_error", ""),
                "since": int(st.get("since", time.time())),
                "samples": st.get("samples", []),
            })
        if dev["enabled"]:
            worker = DeviceWorker(dev, self)
            self.workers[device_id] = worker
            worker.start()

    def remove_device(self, device_id: int) -> None:
        old = self.workers.pop(device_id, None)
        if old:
            old.stop()
        with self.lock:
            self.devices.pop(device_id, None)
            for tid in [k for k, v in self.values.items() if v.get("device_id") == device_id]:
                self.values.pop(tid, None)

    def bump_tags(self, device_id: int) -> None:
        worker = self.workers.get(device_id)
        if worker:
            worker.refresh_tags()

    def after_tags_change(self, device_id: int = 0) -> None:
        """点位增删改的统一收口：刷新设备线程的点位缓存 + 重建计算点位。"""
        if device_id:
            self.bump_tags(device_id)
        self.reload_calc()

    # ---------------------------------------------------------- 计算点位
    def reload_calc(self) -> None:
        """重建计算点位：依赖解析 + 拓扑排序。改公式、改点名、设备改名后都要来一次。"""
        rows = db.query("SELECT * FROM tags WHERE kind='virtual' ORDER BY sort, id")
        all_tags = db.query(
            "SELECT t.id, t.name, COALESCE(d.name,'') AS device_name FROM tags t"
            " LEFT JOIN devices d ON d.id = t.device_id"
        )
        by_name: dict[str, list[int]] = {}
        by_device: dict[tuple[str, str], int] = {}
        for r in all_tags:
            by_name.setdefault(str(r["name"]), []).append(int(r["id"]))
            dev_name = str(r.get("device_name") or "")
            if dev_name:
                by_device.setdefault((dev_name, str(r["name"])), int(r["id"]))
        result = calc.plan(rows, by_name, by_device)
        devices = {str(d["name"]): int(d["id"]) for d in db.query("SELECT id,name FROM devices")}
        alive = {int(r["id"]) for r in rows}
        with self.lock:
            self.calc_rows = result["ordered"]
            self.calc_errors = result["errors"]
            self.calc_index = {"by_name": by_name, "by_device": by_device}
            self.calc_devices = devices
            # 删掉的虚拟点不能在 values 里留尸
            for tid in [k for k, v in self.values.items()
                        if v.get("device_id") == 0 and k not in alive]:
                self.values.pop(tid, None)
        # 公式错 / 引用丢失 / 循环引用：点位挂 bad 质量，大屏上能直接看出是哪个点的问题
        now = int(time.time() * 1000)
        for tid, msg in result["errors"].items():
            self._set_calc(tid, None, "bad", msg, now)
        self._calc_wake.set()

    def _set_calc(self, tid: int, value: Any, quality: str, error: str, now: int) -> None:
        with self.lock:
            if quality != "good":
                value = (self.values.get(tid) or {}).get("v")   # 保留最后好值，曲线不断档
            self.values[tid] = {"v": value, "t": now, "q": quality, "device_id": 0, "e": error}

    def recalc(self) -> None:
        """一轮计算：按拓扑序求值，误差就地记到点位质量里，不影响其它点位。"""
        rows = self.calc_rows
        if not rows:
            return
        now = int(time.time() * 1000)
        with self.lock:
            snap = dict(self.values)
            index = self.calc_index
            devices = dict(self.devices)
        dev_ids = self.calc_devices
        local: dict[int, Any] = {}

        def tag_fn(name: Any) -> Any:
            tid = calc.resolve_ref(str(name), index["by_name"], index["by_device"])
            if tid is None:
                return None
            if tid in local:
                return local[tid]
            return (snap.get(tid) or {}).get("v")

        def online_fn(name: Any) -> bool:
            did = dev_ids.get(str(name))
            if did is None:
                return False
            return (devices.get(did) or {}).get("status") == "online"

        env = {"tag": tag_fn, "online": online_fn}
        for row in rows:
            tid = int(row["id"])
            ready = True
            for dep in row.get("_deps") or []:
                if dep in local:
                    if local[dep] is None:
                        ready = False
                        break
                    continue
                cell = snap.get(dep) or {}
                if cell.get("q") != "good" or cell.get("v") is None:
                    ready = False
                    break
            if not ready:
                local[tid] = None
                self._set_calc(tid, None, "bad", "依赖点位暂无数据", now)
                continue
            try:
                value = calc.normalize_value(calc.run(row.get("expr"), env))
            except calc.ExprError as exc:
                local[tid] = None
                self._set_calc(tid, None, "bad", str(exc), now)
                continue
            except Exception as exc:        # noqa: BLE001 —— 一个公式出错不能拖垮整轮
                local[tid] = None
                self._set_calc(tid, None, "bad", f"{type(exc).__name__}: {exc}", now)
                continue
            if value is None:
                local[tid] = None
                self._set_calc(tid, None, "bad", "计算结果无效（除零或非数字）", now)
                continue
            local[tid] = value
            self._set_calc(tid, value, "good", "", now)
            self._check_alarm(row, value)
            self._record(row, value)

    def _calc_loop(self) -> None:
        while True:
            try:
                self.recalc()
            except Exception:               # noqa: BLE001
                pass
            self._calc_wake.wait(0.5)
            self._calc_wake.clear()

    # ---------------------------------------------------------- 数据写入
    def apply(self, device_id: int, tags: list[dict], values: dict[int, Any], error: str = "") -> None:
        now = int(time.time() * 1000)
        with self.lock:
            for tag in tags:
                tid = tag["id"]
                if tid in values:
                    self.values[tid] = {
                        "v": values[tid],
                        "t": now,
                        "q": "good",
                        "device_id": device_id,
                        "e": "",
                    }
                elif tag.get("_error"):
                    self.values[tid] = {
                        "v": self.values.get(tid, {}).get("v"),
                        "t": now,
                        "q": "bad",
                        "device_id": device_id,
                        "e": tag.get("_error"),
                    }
        for tag in tags:
            tid = tag["id"]
            if tid in values:
                self._check_alarm(tag, values[tid])
                self._record(tag, values[tid])
        if self.calc_rows:
            self._calc_wake.set()          # 有新数据了，计算点位马上跟着重算

    def _record(self, tag: dict, value: Any) -> None:
        if not tag.get("record"):
            return
        if isinstance(value, bool):
            value = 1.0 if value else 0.0
        elif isinstance(value, str):
            return
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return
        tid = tag["id"]
        now = time.time()
        interval = self.record_interval
        last = self._hist_last.get(tid)
        # 按固定采样周期落库（默认 5 秒），避免高频点位把库撑爆
        if last and (now - last[0]) < interval:
            return
        self._hist_last[tid] = (now, numeric)
        try:
            self.history_q.put_nowait((tid, int(now), numeric))
        except queue.Full:
            pass

    def _check_alarm(self, tag: dict, value: Any) -> None:
        """阈值判定：支持回差（deadband）防抖动、延时（delay）防瞬时越限、优先级分级。"""
        if not tag.get("alarm_enabled") or isinstance(value, str):
            # 关闭报警开关后，之前遗留的活动报警要收掉，否则大屏会一直挂着一条永不清除的报警
            if not tag.get("alarm_enabled"):
                tid0 = tag["id"]
                self.alarm_pending.pop(tid0, None)
                with self.lock:
                    left = self.alarms.pop(tid0, None)
                if left:
                    db.execute("UPDATE alarms SET cleared_at=? WHERE id=?",
                               (int(time.time()), left["id"]))
                    notify.on_clear(_notify_item(tag, left))
            return
        try:
            v = float(value)
        except (TypeError, ValueError):
            return
        tid = tag["id"]
        with self.lock:
            current = self.alarms.get(tid)
        prev = (current or {}).get("level")
        band = float(tag.get("alarm_deadband") or 0)
        hihi, high = tag.get("alarm_hihi"), tag.get("alarm_high")
        low, lolo = tag.get("alarm_low"), tag.get("alarm_lolo")

        level = None
        if hihi is not None and v >= hihi:
            level = "hihi"
        elif high is not None and v >= (high - (band if prev in ("high", "hihi") else 0)):
            level = "high"
        elif lolo is not None and v <= lolo:
            level = "lolo"
        elif low is not None and v <= (low + (band if prev in ("low", "lolo") else 0)):
            level = "low"

        if current and current.get("level") == level:
            self.alarm_pending.pop(tid, None)
            return
        if level is None:
            self.alarm_pending.pop(tid, None)
            if current:
                db.execute("UPDATE alarms SET cleared_at=? WHERE id=?", (int(time.time()), current["id"]))
                with self.lock:
                    self.alarms.pop(tid, None)
                notify.on_clear(_notify_item(tag, current))
            return

        # 延时确认：越限要连续保持 delay 秒，抖动一下不报
        delay = max(0, int(tag.get("alarm_delay") or 0))
        if delay > 0:
            nowf = time.time()
            pending = self.alarm_pending.get(tid)
            if not pending or pending[0] != level:
                self.alarm_pending[tid] = (level, nowf)
                return
            if nowf - pending[1] < delay:
                return
        self.alarm_pending.pop(tid, None)

        now = int(time.time())
        msg = f"{tag['name']} {ALARM_LEVELS[level]}：{v:g}{tag.get('unit') or ''}"
        prio = ALARM_PRIORITY.get(level, 2)
        if current:
            db.execute("UPDATE alarms SET cleared_at=? WHERE id=?", (now, current["id"]))
        aid = db.execute(
            "INSERT INTO alarms(tag_id, device_id, level, message, value, ts, ack, priority)"
            " VALUES(?,?,?,?,?,?,0,?)",
            (tid, tag["device_id"], level, msg, v, now, prio),
        )
        with self.lock:
            self.alarms[tid] = {
                "id": aid,
                "tag_id": tid,
                "device_id": tag["device_id"],
                "level": level,
                "message": msg,
                "value": v,
                "ts": now,
                "ack": 0,
                "priority": prio,
                "shelved_until": 0,
            }

        # 推送到企业微信 / 钉钉 / 邮件：只入队，发送在独立线程里做，不拖慢采集
        notify.on_alarm({
            "id": aid,
            "tag_id": tid,
            "tag_name": tag.get("name") or "",
            "device_name": _device_name(tag.get("device_id")),
            "level": level,
            "value": v,
            "unit": tag.get("unit") or "",
            "message": msg,
            "ts": now,
            "priority": prio,
        })

    def patch_alarm(self, alarm_id: int, **fields: Any) -> None:
        """确认 / 搁置后同步运行态，WebSocket 下一帧就能反映出来。"""
        with self.lock:
            for a in self.alarms.values():
                if int(a.get("id") or 0) == int(alarm_id):
                    a.update(fields)

    # ---------------------------------------------------------- 快照
    def snapshot(self) -> dict:
        layout_version = int(db.get_setting("layout_version", "0") or 0)
        with self.lock:
            return {
                "ts": int(time.time() * 1000),
                "layout_version": layout_version,
                "values": self.values.copy(),
                "devices": {k: dict(v) for k, v in self.devices.items()},
                "alarms": {k: dict(v) for k, v in self.alarms.items()},
                "stats": {k: dict(v) for k, v in self.stats.items()},
            }

    # ---------------------------------------------------------- 后台任务
    def _history_writer(self) -> None:
        batch: list[tuple[int, int, float]] = []
        while True:
            try:
                item = self.history_q.get(timeout=2)
                batch.append(item)
                while len(batch) < 500:
                    batch.append(self.history_q.get_nowait())
            except queue.Empty:
                pass
            if batch:
                try:
                    db.execute_many("INSERT INTO history(tag_id, ts, value) VALUES(?,?,?)", batch)
                except Exception:           # noqa: BLE001
                    pass
                batch = []

    def _housekeeper(self) -> None:
        while True:
            try:
                days = int(db.get_setting("history_days", "30") or 30)
                cutoff = int(time.time()) - days * 86400
                try:
                    self.record_interval = max(1.0, float(db.get_setting("record_interval", "5") or 5))
                except ValueError:
                    pass
                db.execute("DELETE FROM history WHERE ts < ?", (cutoff,))
                db.execute("DELETE FROM alarms WHERE cleared_at IS NOT NULL AND cleared_at < ?", (cutoff,))
                # 操作日志单独保留 180 天（审计需要，比历史曲线长）
                db.execute("DELETE FROM oplogs WHERE ts < ?", (int(time.time()) - 180 * 86400,))
            except Exception:               # noqa: BLE001
                pass
            time.sleep(3600)


class DeviceWorker(threading.Thread):
    def __init__(self, device: dict, runtime: Runtime):
        super().__init__(daemon=True, name=f"dev-{device['id']}")
        self.device = device
        self.rt = runtime
        self._stop = threading.Event()
        self._tags_dirty = True
        self._tags: list[dict] = []
        self._driver = None

    def stop(self) -> None:
        self._stop.set()

    def refresh_tags(self) -> None:
        self._tags_dirty = True

    def _load_tags(self) -> list[dict]:
        rows = db.query("SELECT * FROM tags WHERE device_id=? ORDER BY sort, id", (self.device["id"],))
        for row in rows:
            row["_error"] = ""
            row["device_id"] = self.device["id"]
        return rows

    def _stat_ok(self, latency: int, points: int) -> None:
        """一次成功轮询：更新延迟均值/峰值与最近 60 次采样，供诊断页画趋势。"""
        with self.rt.lock:
            st = self.rt.stats.setdefault(self.device["id"], {})
            reads = int(st.get("reads", 0)) + 1
            avg = float(st.get("latency_avg", 0) or 0)
            st["reads"] = reads
            st["points"] = points
            st["latency"] = latency
            st["latency_avg"] = round((avg * (reads - 1) + latency) / reads, 1) if reads > 1 else float(latency)
            st["latency_max"] = max(int(st.get("latency_max", 0) or 0), latency)
            st["last_cycle"] = int(time.time())
            st["last_error"] = ""
            samples = list(st.get("samples") or [])
            samples.append([int(time.time()), latency])
            st["samples"] = samples[-60:]

    def _stat_error(self, message: str) -> None:
        with self.rt.lock:
            st = self.rt.stats.setdefault(self.device["id"], {})
            st["errors"] = int(st.get("errors", 0)) + 1
            st["last_error"] = (message or "")[:300]
            st["last_cycle"] = int(time.time())

    def _set_status(self, status: str, error: str = "") -> None:
        with self.rt.lock:
            # 设备已被删除时线程可能还在收尾，不能把它重新塞回运行态
            if self.device["id"] not in self.rt.devices:
                return
            info = self.rt.devices.setdefault(self.device["id"], {"id": self.device["id"]})
            changed = info.get("status") != status
            info["status"] = status
            info["error"] = error
            if status == "online":
                info["last_ok"] = int(time.time())
        if changed:
            db.execute(
                "UPDATE devices SET status=?, last_error=?, last_ok=? WHERE id=?",
                (status, error[:500], int(time.time()), self.device["id"]),
            )

    def run(self) -> None:
        cfg = json.loads(self.device.get("config") or "{}")
        interval = float(self.device.get("poll_interval") or 1.0)
        while not self._stop.is_set():
            try:
                self._driver = create_driver(self.device["driver"], cfg)
                self._driver.connect()
            except Exception as exc:        # noqa: BLE001
                # 连不上也要计数，否则诊断页会出现“通讯异常但累计错误 0”的矛盾
                self._stat_error(str(exc))
                self._set_status("error", str(exc))
                self._stop.wait(RETRY_SECONDS)
                continue

            self._tags_dirty = True
            self._set_status("online", "")
            cycle_errors = 0
            while not self._stop.is_set():
                if self._tags_dirty:
                    self._tags = self._load_tags()
                    self._tags_dirty = False
                    with self.rt.lock:
                        info = self.rt.devices.setdefault(self.device["id"], {})
                        info["points"] = len(self._tags)
                if not self._tags:
                    self._stop.wait(1.0)
                    continue

                started = time.time()
                try:
                    values = self._driver.read_tags(self._tags)
                    self.rt.apply(self.device["id"], self._tags, values)
                    self._stat_ok(int((time.time() - started) * 1000), len(self._tags))
                    cycle_errors = 0
                    if self.rt.devices.get(self.device["id"], {}).get("status") != "online":
                        self._set_status("online", "")
                except DriverError as exc:
                    cycle_errors += 1
                    self._stat_error(str(exc))
                    self._set_status("error", str(exc))
                    break
                except Exception as exc:    # noqa: BLE001
                    cycle_errors += 1
                    self._stat_error(f"{type(exc).__name__}: {exc}")
                    self._set_status("error", f"{type(exc).__name__}: {exc}")
                    if cycle_errors >= 3:
                        break

                elapsed = time.time() - started
                self._stop.wait(max(0.05, interval - elapsed))

            try:
                if self._driver:
                    self._driver.close()
            except Exception:               # noqa: BLE001
                pass
            if not self._stop.is_set():
                self._stop.wait(RETRY_SECONDS)
            else:
                break
        self._set_status("offline", "")


runtime = Runtime()


def write_tag_value(tag: dict, value: Any) -> Any:
    """写值走独立短连接，避免与采集线程抢同一个 socket。返回写后回读值（读不到返回 None）。"""
    dev = db.one("SELECT * FROM devices WHERE id=?", (tag["device_id"],))
    if not dev:
        raise DriverError("点位所属设备不存在")
    driver = create_driver(dev["driver"], json.loads(dev["config"] or "{}"))
    driver.connect()
    try:
        driver.write_tag(tag, value)
        try:
            back = driver.read_tags([tag]) or {}
            return back.get(int(tag.get("id", 0)))
        except Exception:
            return None
    finally:
        driver.close()