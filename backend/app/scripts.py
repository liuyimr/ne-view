"""NE Script 调度器：把受限脚本放到独立子进程里跑，带超时、写值审计与最近运行结果。

线程模型：
- tick 线程 0.5s 扫一遍触发条件（启动 / 定时 / 点位变化 / 新报警）；
- worker 线程串行执行，避免多个脚本同时抢 PLC 连接；
- 每次执行起一个 python 子进程（script_runner.py），超时直接 kill，采集线程不受影响。
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from . import db, engine
from .script_runner import validate_code

TRIGGERS = {"start": "启动时执行一次", "timer": "定时执行", "tag": "点位变化时", "alarm": "出现新报警时"}
EDGES = {"any": "任意变化", "rise": "上升 / 置 1", "fall": "下降 / 置 0"}
ROLE_KEYS = ("admin", "engineer", "operator")
TIMEOUT_SEC = 6.0
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "script_runner.py")

EXAMPLES: list[dict] = [
    {
        "name": "高温报警联动",
        "trigger": "tag", "edge": "rise",
        "desc": "点位「电机温度」超过 75 时打开冷却阀并记一条日志（示例点位名按现场改）",
        "code": (
            "t = read('电机温度', 0)\n"
            "if t > 75:\n"
            "    log('温度偏高：', t)\n"
            "    write('冷却阀', 1)\n"
        ),
    },
    {
        "name": "整点产量快照",
        "trigger": "timer", "interval_sec": 3600,
        "desc": "每小时把当前产量记到日志，方便回看（定时脚本）",
        "code": (
            "qty = read('实时产量', 0)\n"
            "log('整点产量', qty, '时间', now())\n"
        ),
    },
    {
        "name": "夜间自动停机",
        "trigger": "timer", "interval_sec": 300,
        "desc": "22:00–06:00 之间把「运行使能」置 0，其余时间不动作",
        "code": (
            "h = int(now()[11:13])\n"
            "if h >= 22 or h < 6:\n"
            "    if read('运行使能', 0) == 1:\n"
            "        write('运行使能', 0)\n"
            "        log('进入夜间，已停机')\n"
        ),
    },
    {
        "name": "设备掉线提醒",
        "trigger": "timer", "interval_sec": 60,
        "desc": "设备离线时写日志（可改成写报警点位或置维护标志）",
        "code": (
            "if not online('1# 装配线'):\n"
            "    log('1# 装配线离线', now())\n"
        ),
    },
    {
        "name": "启动初始化",
        "trigger": "start",
        "desc": "系统启动后把累计量清零、输出置安全值（谨慎使用，示例只写日志）",
        "code": (
            "log('NE Script 启动，设备数：', ctx.get('devices', 0))\n"
        ),
    },
]


def _val_txt(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def role_can_write(row: dict, role: str) -> bool:
    if (role or "") == "admin":
        return True
    allow = [p for p in str((row or {}).get("write_roles") or "").split(",") if p]
    return not allow or role in allow


def _tag_rows() -> list[dict]:
    return db.query(
        "SELECT t.*, d.name AS device_name, d.enabled AS device_enabled "
        "FROM tags t LEFT JOIN devices d ON d.id = t.device_id ORDER BY t.device_id, t.sort, t.id"
    )


class ScriptManager:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.scripts: dict[int, dict] = {}
        self.state: dict[int, dict] = {}
        self.queue: queue.Queue = queue.Queue(maxsize=50)
        self.pending: set[int] = set()
        self.started = False
        self._stop = threading.Event()
        self._tick_thread: threading.Thread | None = None
        self._worker_thread: threading.Thread | None = None
        self.last_error = ""

    # ---------------------------------------------------------- 生命周期
    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.reload()
        self._tick_thread = threading.Thread(target=self._tick_loop, name="script-tick", daemon=True)
        self._worker_thread = threading.Thread(target=self._work_loop, name="script-worker", daemon=True)
        self._tick_thread.start()
        self._worker_thread.start()

    def stop(self) -> None:
        self._stop.set()

    def reload(self) -> None:
        rows = db.query("SELECT * FROM scripts ORDER BY sort, id")
        with self.lock:
            self.scripts = {int(r["id"]): r for r in rows}
            now = time.time()
            for sid, row in self.scripts.items():
                st = self.state.get(sid)
                if st is None:
                    st = {"last_fire": 0, "last_value": None, "last_alarm_id": None, "next_due": now}
                    self.state[sid] = st
                    if row["trigger"] == "tag" and row.get("tag_id"):
                        st["last_value"] = self._value(row["tag_id"])
                    if row["trigger"] == "alarm":
                        got = db.one("SELECT COALESCE(MAX(id),0) AS m FROM alarms") or {}
                        st["last_alarm_id"] = int(got.get("m") or 0)
                if row["trigger"] == "timer":
                    st.setdefault("next_due", now)
            for sid in list(self.state):
                if sid not in self.scripts:
                    self.state.pop(sid, None)

    def _value(self, tag_id: int) -> Any:
        item = engine.runtime.values.get(int(tag_id)) or {}
        return item.get("v")

    # ---------------------------------------------------------- 触发扫描
    def _tick_loop(self) -> None:
        time.sleep(2.0)                      # 等采集引擎先跑起来
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:         # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.5)

    def _due(self, row: dict, st: dict, now: float) -> dict | None:
        trig = row.get("trigger") or "timer"
        sid = int(row["id"])
        if trig == "start":
            if not st.get("fired_start"):
                st["fired_start"] = True
                return {"kind": "start", "label": TRIGGERS["start"]}
        elif trig == "timer":
            if now >= float(st.get("next_due") or 0):
                interval = max(1, min(int(row.get("interval_sec") or 60), 86400))
                st["next_due"] = now + interval
                return {"kind": "timer", "label": f"每 {interval} 秒"}
        elif trig == "tag":
            tag_id = row.get("tag_id")
            if not tag_id:
                return None
            cur = self._value(tag_id)
            prev = st.get("last_value")
            st["last_value"] = cur
            if cur is None or prev is None or cur == prev:
                return None
            edge = row.get("edge") or "any"
            up = (float(cur) > float(prev)) if _isnum(cur) and _isnum(prev) else bool(cur) and not bool(prev)
            down = not up
            hit = edge == "any" or (edge == "rise" and up) or (edge == "fall" and down)
            if hit and now - float(st.get("last_fire") or 0) >= 1.0:
                st["last_fire"] = now
                return {"kind": "tag", "label": f"点位变化（{EDGES.get(edge, edge)}）", "from": prev, "to": cur}
        elif trig == "alarm":
            last = int(st.get("last_alarm_id") or 0)
            fresh = db.query("SELECT * FROM alarms WHERE id > ? ORDER BY id LIMIT 5", (last,))
            if fresh:
                st["last_alarm_id"] = int(fresh[-1]["id"])
                a = fresh[-1]
                return {"kind": "alarm", "label": "新报警", "alarm": a.get("message"), "level": a.get("level")}
        return None

    def _tick(self) -> None:
        now = time.time()
        with self.lock:
            items = list(self.scripts.items())
        for sid, row in items:
            if not int(row.get("enabled") or 0):
                continue
            st = self.state.get(sid)
            if st is None:
                continue
            trig = self._due(row, st, now)
            if not trig:
                continue
            if sid in self.pending:
                continue
            self.pending.add(sid)
            try:
                self.queue.put_nowait((sid, trig, "system", True))
            except queue.Full:
                self.pending.discard(sid)

    # ---------------------------------------------------------- 执行
    def _work_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sid, trig, username, apply = self.queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                row = db.one("SELECT * FROM scripts WHERE id=?", (sid,))
                if row and int(row.get("enabled") or 0):
                    self.run_row(row, trig, username, apply)
            except Exception as exc:         # noqa: BLE001
                self.last_error = f"脚本 {sid} 执行异常：{type(exc).__name__}: {exc}"
            finally:
                self.pending.discard(sid)

    def run_row(self, row: dict, trigger: dict, username: str, apply: bool = True,
                role: str = "admin") -> dict:
        started = time.time()
        code = row.get("code") or ""
        ok, err = validate_code(code)
        if not ok:
            return self._finish(row, False, err, [], [], int((time.time() - started) * 1000), trigger)

        tag_rows = _tag_rows()
        snap = engine.runtime.snapshot()
        values = snap.get("values") or {}
        tags = []
        for t in tag_rows:
            v = values.get(t["id"]) or {}
            tags.append({
                "id": t["id"], "name": t["name"], "device": t.get("device_name") or "",
                "unit": t.get("unit") or "", "value": v.get("v"), "quality": v.get("q") or "bad",
            })
        # 运行时的 devices 只有 id/status，名称要从设备表拿
        dev_status = snap.get("devices", {})
        devices = [
            {"name": r["name"], "online": (dev_status.get(r["id"]) or {}).get("status") == "online"}
            for r in db.query("SELECT id, name FROM devices ORDER BY id")
        ]
        job = {
            "code": code, "trigger": trigger,
            "tags": tags, "devices": devices,
            "limits": {"writes": 50, "logs": 200},
        }

        tmp = tempfile.mkdtemp(prefix="ne_script_")
        job_path = os.path.join(tmp, "job.json")
        out_path = os.path.join(tmp, "out.json")
        error = ""
        data: dict = {}
        try:
            with open(job_path, "w", encoding="utf-8") as fh:
                json.dump(job, fh, ensure_ascii=False)
            proc = subprocess.run(
                [sys.executable, RUNNER, job_path, out_path],
                cwd=os.path.dirname(RUNNER), timeout=TIMEOUT_SEC,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if os.path.exists(out_path):
                with open(out_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            else:
                error = f"脚本无输出（退出码 {proc.returncode}）" + (proc.stderr or "")[:200]
        except subprocess.TimeoutExpired:
            error = f"执行超时（>{TIMEOUT_SEC:.0f} 秒）已被强制终止"
        except Exception as exc:             # noqa: BLE001
            error = f"执行失败：{type(exc).__name__}: {exc}"
        finally:
            for path in (job_path, out_path):
                try:
                    os.remove(path)
                except OSError:
                    pass
            try:
                os.rmdir(tmp)
            except OSError:
                pass

        if not error:
            error = str(data.get("error") or "")
        logs = [str(x) for x in (data.get("logs") or [])][:200]
        raw_writes = data.get("writes") or []
        applied: list[dict] = []
        if not error and raw_writes:
            applied = self._apply_writes(row, raw_writes, trigger, username, apply, role)
            failed = [w for w in applied if not w.get("ok")]
            if failed:
                error = "；".join(w.get("error", "写值失败") for w in failed[:3])
        ms = int(data.get("duration_ms") or (time.time() - started) * 1000)
        return self._finish(row, not error, error, logs, applied, ms, trigger)

    def _apply_writes(self, script: dict, writes: list[dict], trigger: dict,
                      username: str, apply: bool, role: str) -> list[dict]:
        out: list[dict] = []
        snap = engine.runtime.snapshot()
        online = {d_id: d.get("status") == "online" for d_id, d in snap.get("devices", {}).items()}
        label = trigger.get("label") or trigger.get("kind") or ""
        for w in writes[:50]:
            tid = w.get("id")
            value = w.get("value")
            row = db.one("SELECT * FROM tags WHERE id=?", (tid,))
            base = dict(kind="script", username=f"script:{script.get('name', '')}", tag_id=tid,
                        tag_name=(row or {}).get("name", str(w.get("name") or "")),
                        device_name="", value=_val_txt(value))
            if not row:
                out.append({"id": tid, "ok": False, "error": f"点位 {tid} 不存在"})
                db.oplog(ok=False, message=f"[脚本 {script.get('name')}] 点位不存在", **base)
                continue
            if not int(row.get("writable") or 0):
                out.append({"id": tid, "ok": False, "error": f"点位「{row['name']}」未开启写入"})
                db.oplog(ok=False, message=f"[脚本 {script.get('name')}] 未开启写入（{label}）", **base)
                continue
            if not role_can_write(row, role):
                out.append({"id": tid, "ok": False, "error": f"角色 {role} 无权写「{row['name']}」"})
                db.oplog(ok=False, message=f"[脚本 {script.get('name')}] 角色越权（{label}）", **base)
                continue
            if not online.get(row["device_id"]):
                out.append({"id": tid, "ok": False, "error": f"设备离线，未下发「{row['name']}」"})
                db.oplog(ok=False, message=f"[脚本 {script.get('name')}] 设备离线，未下发（{label}）", **base)
                continue
            if not apply:
                out.append({"id": tid, "ok": True, "skipped": True, "name": row["name"], "value": value})
                continue
            try:
                back = engine.write_tag_value(_tag_out(row), value)
            except Exception as exc:         # noqa: BLE001
                msg = f"{type(exc).__name__}: {exc}"
                out.append({"id": tid, "ok": False, "error": msg})
                db.oplog(ok=False, message=f"[脚本 {script.get('name')}] 下发失败：{msg}（{label}）", **base)
                continue
            out.append({"id": tid, "ok": True, "name": row["name"], "value": value})
            db.oplog(ok=True, message=f"[脚本 {script.get('name')}] 下发成功（{label}）", **base)
        return out

    def _finish(self, row: dict, ok: bool, error: str, logs: list[str],
                writes: list[dict], ms: int, trigger: dict) -> dict:
        sid = int(row["id"])
        status = "ok" if ok else "error"
        summary = (f"{len(writes)} 次写值 · {len(logs)} 条日志" if ok else error)[:300]
        db.execute(
            "UPDATE scripts SET last_run=?, last_status=?, last_message=?, last_ms=? WHERE id=?",
            (int(time.time()), status, summary, int(ms), sid),
        )
        username = f"script:{row.get('name', '')}"
        if ok and not logs:
            db.oplog(kind="script", username=username, ok=True,
                     message=f"[脚本 {row.get('name')}] 运行成功：{summary}")
        for message in logs:
            db.oplog(kind="script", username=username, ok=ok,
                     message=f"[脚本 {row.get('name')}] {message}")
        if not ok:
            db.oplog(kind="script", username=username, ok=False,
                     message=f"[脚本 {row.get('name')}] 运行失败：{error}（触发：{trigger.get('label', '')}）")
        with self.lock:
            cached = self.scripts.get(sid)
            if cached:
                cached.update({"last_run": int(time.time()), "last_status": status,
                               "last_message": summary, "last_ms": int(ms)})
        return {"ok": ok, "error": error, "logs": logs, "writes": writes,
                "duration_ms": int(ms), "trigger": trigger}

    # ---------------------------------------------------------- 手动试运行
    def run_now(self, sid: int, user: dict, apply: bool) -> dict:
        row = db.one("SELECT * FROM scripts WHERE id=?", (sid,))
        if not row:
            raise LookupError("脚本不存在")
        trig = {"kind": "manual", "label": "手动试运行" + ("" if apply else "（不写值）")}
        return self.run_row(row, trig, user.get("u", ""), apply, role=user.get("r") or "operator")


manager = ScriptManager()


def _isnum(v: Any) -> bool:
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def _tag_out(row: dict) -> dict:
    """与 api._tag_out 对齐的最小字段集，供驱动写值使用。"""
    out = dict(row)
    for key in ("tags", "options", "sim", "write_roles"):
        out.pop(key, None)
    for key in ("id", "device_id", "length", "writable", "record", "alarm_enabled", "sort"):
        if out.get(key) is not None:
            out[key] = int(out[key])
    out["scale"] = float(out.get("scale") or 1)
    out["offset"] = float(out.get("offset") or 0)
    out["decimals"] = int(out.get("decimals") or 0)
    return out