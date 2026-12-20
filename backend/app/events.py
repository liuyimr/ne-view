"""组件事件动作链 + 按住（jog）会话守护。

设计原则（与组态软件一致，避免把任意脚本塞进浏览器）：

1. 有副作用的动作（写值 / 点动 / 按住 / 释放 / 脚本）**一律在服务端执行并审计**，
   前端只上报 ``widget_id + event``，不接触点位 ID 和值，防止越权与篡改。
2. 无副作用的动作（切屏 / 显隐 / 打开链接 / 声音 / 语音 / 提示）编译成 ``steps``
   交前端执行，前端按返回顺序播放。
3. 顺序严格：链里的 ``delay`` 由服务端 sleep 保证，所以「延时 2 秒再写值」这类
   组合不会乱序；单链总延时上限 5 秒，避免长期占住请求线程。
4. 按住（jog）必须有死区保护：会话 + 心跳 + 超时自动写 0，断网 / 手指滑出 /
   来电切后台都不会把输出卡在 1。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from . import db, engine
from . import calc
from . import scripts as scripting

# 动作白名单（编辑器只允许这些，服务端也只认这些）
ACTIONS = (
    "confirm", "nav", "write", "pulse", "hold", "release",
    "show", "hide", "open_url", "delay", "sound", "toast", "script",
)
WRITE_ACTS = {"write", "pulse", "hold", "release"}
CLIENT_ACTS = {"nav", "show", "hide", "open_url", "sound", "toast"}

MAX_ACTIONS = 10          # 单次事件最多 10 个动作
MAX_WRITES = 5            # 其中写值类最多 5 个
MAX_DELAY_MS = 5000       # 单链累计延时上限
EVENT_GAP_MS = 500        # 同一账号同一组件同一事件的最小间隔
PARAM_MAX = 8             # 切屏动作最多带 8 个参数
PARAM_LEN = 200           # 单个参数字符上限

# 按住会话：tag_id -> 会话
_HOLDS: dict[int, dict] = {}
_HOLD_LOCK = threading.Lock()
HOLD_TTL_MS = 2500        # 心跳窗口：断网超过这个时间自动复位
HOLD_MAX_MS = 60000       # 单次按住最长时长，超过强制复位
_guard_started = False

_EVENT_GUARD: dict[tuple, float] = {}
_GUARD_LOCK = threading.Lock()


# ------------------------------------------------------------------ 工具
def _now_ms() -> float:
    return time.time() * 1000.0


def _tag_row(tag_id: Any) -> dict | None:
    try:
        tid = int(tag_id)
    except (TypeError, ValueError):
        return None
    return db.one("SELECT * FROM tags WHERE id=?", (tid,))


def _widget_events(widget: dict) -> dict:
    import json

    opts = widget.get("options")
    if isinstance(opts, str):
        try:
            opts = json.loads(opts or "{}")
        except json.JSONDecodeError:
            opts = {}
    ev = (opts or {}).get("events") or {}
    return ev if isinstance(ev, dict) else {}


# ------------------------------------------------------------------ 切屏参数
def _live_tag(ref: Any) -> Any:
    """按「设备名.点位名」或点位名取实时值，取不到给 None。"""
    text = str(ref or "").strip()
    if not text:
        return None
    rows = db.query("SELECT id FROM tags WHERE name=?", (text,))
    if not rows and "." in text:
        dev, _, name = text.rpartition(".")
        rows = db.query(
            "SELECT t.id FROM tags t JOIN devices d ON d.id=t.device_id "
            "WHERE t.name=? AND d.name=?", (name.strip(), dev.strip()))
    if len(rows) != 1:
        return None
    one = engine.runtime.values.get(int(rows[0]["id"])) or {}
    return one.get("v")


def _fmt_param(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        if value != value:            # NaN
            return ""
        return ("%g" % value)
    return str(value)[:PARAM_LEN]


_EXPR_MARKS = ("tag(", "read(", "param(", "online(", "now(", "timestamp(",
               "abs(", "min(", "max(", "round(", "int(", "float(", "len(")


def eval_param_text(raw: Any, ctx: dict | None = None) -> str:
    """把动作里的参数值转成字符串：支持字面量，也支持 tag("...") 这类表达式。

    参数是给人看的上下文（比如设备名），求值失败就按原文传，不阻断整条动作链。
    """
    text = "" if raw is None else str(raw).strip()
    if not text:
        return ""
    if text[0] in "\"'" and text[-1] == text[0] and len(text) > 1:
        return text[1:-1][:PARAM_LEN]
    looks_expr = any(m in text for m in _EXPR_MARKS)
    if not looks_expr and not any(op in text for op in (" ? ", " : ", "+", "&&", "||")):
        return text[:PARAM_LEN]
    try:
        val = calc.run(text, {
            "tag": _live_tag, "read": _live_tag,
            "params": ctx or {},
        })
    except Exception:                  # noqa: BLE001
        return text[:PARAM_LEN]
    return _fmt_param(val)


def parse_nav_params(raw: Any, ctx: dict | None = None) -> dict:
    """解析切屏动作的 params：可以是 dict，或每行 key=值 的文本。"""
    out: dict[str, str] = {}
    if not raw:
        return out
    if isinstance(raw, dict):
        items = list(raw.items())
    else:
        items = []
        for line in str(raw).replace("\r", "").split("\n"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            items.append((k.strip(), v.strip()))
    for key, val in items:
        key = str(key or "").strip()
        if not key or len(out) >= PARAM_MAX:
            continue
        out[key[:32]] = eval_param_text(val, ctx)
    return out


# ------------------------------------------------------------------ 按住 jog
def _hold_audit(tag: dict, user: str, ip: str, ok: bool, message: str, value: str) -> None:
    dev = db.one("SELECT name FROM devices WHERE id=?", (tag.get("device_id"),)) or {}
    db.oplog(kind="hold", username=user, tag_id=tag.get("id"), tag_name=tag.get("name"),
             device_name=dev.get("name", ""), value=value, ok=ok, message=message, ip=ip)


def _hold_write_zero(tag_id: int, note: str) -> None:
    """按住结束/超时统一走这里：重新查一次点位，写 0 并审计。"""
    from .api import _write_once

    with _HOLD_LOCK:
        sess = _HOLDS.pop(tag_id, None)
    if not sess:
        return
    tag = _tag_row(tag_id)
    if not tag:
        return
    dur = (time.time() - sess["started"])
    ok, msg, _back = _write_once(tag, 0, {"u": sess["user"]}, sess["ip"],
                                 note=f"{note}（持续 {dur:.1f}s）：")
    _hold_audit(tag, sess["user"], sess["ip"], ok,
                f"{note}（持续 {dur:.1f}s）", "0")


def hold_begin(tag: dict, value: Any, user: dict, ip: str, max_ms: int = 0) -> dict:
    """开始一次按住：写 value 并登记会话，返回会话信息。"""
    from .api import _write_block_reason, _write_once, _cancel_pulse

    code, reason = _write_block_reason(tag, user)
    if code:
        _hold_audit(tag, user.get("u", ""), ip, False, reason, str(value))
        raise PermissionError(reason)
    _cancel_pulse(tag["id"])
    # 同一点位已有别人按住：先复位旧的，避免输出被两个会话拉扯
    if _HOLDS.get(tag["id"]):
        _hold_write_zero(tag["id"], "按住会话被新的按住接管，先复位")
    ok, msg, back = _write_once(tag, value, user, ip, note="按住开始：")
    if not ok:
        _hold_audit(tag, user.get("u", ""), ip, False, msg, str(value))
        raise RuntimeError(msg)
    cap = max(3000, min(int(max_ms or HOLD_MAX_MS), 300000))
    now = _now_ms()
    with _HOLD_LOCK:
        _HOLDS[tag["id"]] = {
            "value": value, "user": user.get("u", ""), "ip": ip,
            "started": time.time(), "deadline": now + HOLD_TTL_MS, "max_deadline": now + cap,
            "tag_name": tag["name"],
        }
    return {"ok": True, "ttl_ms": HOLD_TTL_MS, "max_ms": cap, "readback": back}


def hold_heartbeat(tag_id: int, user: dict) -> dict:
    with _HOLD_LOCK:
        sess = _HOLDS.get(tag_id)
        if not sess:
            return {"ok": False, "expired": True}
        if sess["user"] != (user or {}).get("u", ""):
            raise PermissionError("按住会话属于其他账号")
        now = _now_ms()
        if now > sess["max_deadline"]:
            expired = True
        else:
            sess["deadline"] = min(now + HOLD_TTL_MS, sess["max_deadline"])
            expired = False
    if expired:
        _hold_write_zero(tag_id, "按住超过时长上限，强制复位")
        return {"ok": False, "expired": True}
    return {"ok": True, "expired": False, "ttl_ms": HOLD_TTL_MS}


def hold_release(tag_id: int, user: dict) -> dict:
    with _HOLD_LOCK:
        sess = _HOLDS.get(tag_id)
        if sess and sess["user"] not in ("", (user or {}).get("u", "")):
            raise PermissionError("按住会话属于其他账号")
    if not sess:
        return {"ok": True, "already": True}
    _hold_write_zero(tag_id, "按住释放")
    return {"ok": True, "already": False}


def cancel_hold(tag_id: int, note: str = "被新的写值覆盖，按住提前复位") -> None:
    """手动写值 / 点动前调用，避免按住定时器把新写入的值改回 0。"""
    if _HOLDS.get(tag_id):
        _hold_write_zero(tag_id, note)


def active_holds() -> list[dict]:
    with _HOLD_LOCK:
        return [{"tag_id": k, **v} for k, v in _HOLDS.items()]


def _scan_once() -> None:
    now = _now_ms()
    expired: list[tuple[int, str]] = []
    with _HOLD_LOCK:
        for tid, sess in list(_HOLDS.items()):
            if now > sess["deadline"]:
                expired.append((tid, "按住心跳超时，自动复位"))
            elif now > sess["max_deadline"]:
                expired.append((tid, "按住超过时长上限，强制复位"))
    for tid, note in expired:
        _hold_write_zero(tid, note)


def start_hold_guard() -> None:
    """后台守护：每 200ms 扫一次超时的按住会话。"""
    global _guard_started
    if _guard_started:
        return
    _guard_started = True

    def _loop() -> None:
        while True:
            try:
                _scan_once()
            except Exception:               # noqa: BLE001
                pass
            time.sleep(0.2)

    t = threading.Thread(target=_loop, name="ne-hold-guard", daemon=True)
    t.start()


# ------------------------------------------------------------------ 限流
def _guard_hit(key: tuple) -> bool:
    """True 表示这次要丢弃（距上次太近）。"""
    now = _now_ms()
    with _GUARD_LOCK:
        last = _EVENT_GUARD.get(key) or 0
        if now - last < EVENT_GAP_MS:
            return True
        _EVENT_GUARD[key] = now
        if len(_EVENT_GUARD) > 2000:        # 简单防膨胀
            for k, ts in list(_EVENT_GUARD.items()):
                if now - ts > 60000:
                    _EVENT_GUARD.pop(k, None)
    return False


# ------------------------------------------------------------------ 动作链
def normalize_actions(raw: Any) -> list[dict]:
    """清洗动作链：丢掉非法动作，裁剪数量。"""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        act = str(item.get("act") or "").strip()
        if act not in ACTIONS:
            continue
        one = {"act": act, "on": item.get("on", 1) not in (0, False, "0", "false")}
        for k in ("tag", "value", "ms", "max_ms", "screen", "widget", "url", "text",
                  "title", "kind", "id", "msg", "params"):
            if k in item:
                one[k] = item[k]
        out.append(one)
        if len(out) >= MAX_ACTIONS:
            break
    return out


def _check_write_budget(actions: list[dict]) -> str:
    writes = [a for a in actions if a["act"] in WRITE_ACTS and a.get("on", True)]
    if len(writes) > MAX_WRITES:
        return f"单次事件最多 {MAX_WRITES} 个写值动作"
    delay = sum(int(a.get("ms") or 0) for a in actions if a["act"] == "delay" and a.get("on", True))
    if delay > MAX_DELAY_MS:
        return f"单次事件累计延时不能超过 {MAX_DELAY_MS} ms"
    return ""


def _script_ok(user: dict) -> bool:
    return (user or {}).get("r") in ("admin", "engineer")


def run_chain(widget: dict, event: str, user: dict | None, ip: str,
              dry_run: bool = False) -> dict:
    """执行组件事件动作链。返回 {ok, steps, results, error}。"""
    from .api import _write_block_reason, _write_once, _cancel_pulse, _PULSE_TIMERS, _PULSE_LOCK

    actions = [a for a in normalize_actions(_widget_events(widget).get(event)) if a.get("on", True)]
    if not actions:
        return {"ok": True, "steps": [], "results": [], "empty": True}
    budget = _check_write_budget(actions)
    if budget:
        return {"ok": False, "steps": [], "results": [], "error": budget}

    steps: list[dict] = []
    results: list[dict] = []
    user = user or {}
    total_delay = 0

    for idx, act in enumerate(actions):
        kind = act["act"]
        label = f"动作{idx + 1}"
        try:
            # 编辑器里新建后没填参数的空动作直接跳过，不报错也不算失败
            if kind == "toast" and not str(act.get("text") or "").strip():
                results.append({"act": kind, "ok": True, "msg": "空提示，已跳过"})
                continue
            if kind == "sound" and str(act.get("kind") or "beep") == "speak" \
                    and not str(act.get("text") or "").strip():
                results.append({"act": kind, "ok": True, "msg": "空语音内容，已跳过"})
                continue

            if kind == "confirm":
                # 前端在发请求前已经弹过确认，这里只做记录
                results.append({"act": kind, "ok": True, "msg": "前端确认"})
                continue

            if kind == "delay":
                ms = max(0, min(int(act.get("ms") or 0), MAX_DELAY_MS))
                total_delay += ms
                if total_delay > MAX_DELAY_MS:
                    return {"ok": False, "steps": steps, "results": results,
                            "error": f"累计延时超过 {MAX_DELAY_MS} ms"}
                if not dry_run and ms:
                    time.sleep(ms / 1000.0)
                results.append({"act": kind, "ok": True, "msg": f"等待 {ms}ms"})
                continue

            if kind == "script":
                sid = int(act.get("id") or 0)
                if not sid:
                    return {"ok": False, "steps": steps, "results": results, "error": f"{label}：未选择脚本"}
                if not _script_ok(user):
                    return {"ok": False, "steps": steps, "results": results,
                            "error": "事件触发脚本需要工程师及以上权限"}
                if dry_run:
                    results.append({"act": kind, "ok": True, "msg": f"将运行脚本 #{sid}"})
                    continue
                out = scripting.manager.run_now(sid, user, True)
                ok = bool(out.get("ok", True)) if isinstance(out, dict) else True
                results.append({"act": kind, "ok": ok, "msg": f"脚本 #{sid} 已运行"})
                if not ok:
                    return {"ok": False, "steps": steps, "results": results,
                            "error": f"{label}：脚本执行失败"}
                continue

            if kind in WRITE_ACTS:
                if not user.get("u"):
                    return {"ok": False, "steps": steps, "results": results,
                            "error": f"{label}：需要登录后才能执行写值动作"}
                row = _tag_row(act.get("tag"))
                if not row:
                    return {"ok": False, "steps": steps, "results": results, "error": f"{label}：点位不存在"}
                code, reason = _write_block_reason(row, user)
                if code:
                    return {"ok": False, "steps": steps, "results": results, "error": f"{label}：{reason}"}
                if kind == "hold":
                    if dry_run:
                        results.append({"act": kind, "ok": True, "msg": f"将按住 {row['name']}"})
                        continue
                    info = hold_begin(row, act.get("value", 1), user, ip, int(act.get("max_ms") or 0))
                    results.append({"act": kind, "ok": True, "msg": f"按住 {row['name']}",
                                    "hold": info, "tag_id": row["id"]})
                    continue
                if kind == "release":
                    if dry_run:
                        results.append({"act": kind, "ok": True, "msg": f"将释放 {row['name']}"})
                        continue
                    info = hold_release(row["id"], user)
                    results.append({"act": kind, "ok": True, "msg": f"释放 {row['name']}",
                                    "hold": info, "tag_id": row["id"]})
                    continue
                value = act.get("value", 1)
                if dry_run:
                    results.append({"act": kind, "ok": True, "msg": f"将写 {row['name']} = {value}"})
                    continue
                _cancel_pulse(row["id"])
                cancel_hold(row["id"], "被事件写值覆盖，按住提前复位")
                if kind == "pulse":
                    ms = max(100, min(int(act.get("ms") or 800), 10000))
                    ok, msg, _back = _write_once(row, value, user, ip, note=f"事件点动（{ms}ms 后自动复位）：")
                    if ok:
                        def _reset(row=row, user=user, ip=ip):
                            try:
                                fresh = _tag_row(row["id"])
                                if fresh:
                                    _write_once(fresh, 0, user, ip, note="事件点动自动复位：")
                            except Exception:   # noqa: BLE001
                                pass
                        timer = threading.Timer(ms / 1000.0, _reset)
                        timer.daemon = True
                        with _PULSE_LOCK:
                            _PULSE_TIMERS[row["id"]] = timer
                        timer.start()
                else:
                    ok, msg, _back = _write_once(row, value, user, ip, note=f"组件事件（{event}）：")
                results.append({"act": kind, "ok": ok, "msg": msg, "tag": row["name"]})
                if not ok:
                    return {"ok": False, "steps": steps, "results": results, "error": f"{label}：{msg}"}
                continue

            # 以下为前端动作，不产生副作用，交给前端按顺序执行
            if kind == "nav":
                sid = int(act.get("screen") or 0)
                if not sid or not db.one("SELECT id FROM screens WHERE id=?", (sid,)):
                    return {"ok": False, "steps": steps, "results": results, "error": f"{label}：目标屏幕不存在"}
                step = {"act": "nav", "screen": sid}
                pinfo = parse_nav_params(act.get("params")) if act.get("params") else {}
                if pinfo:
                    step["params"] = pinfo
                steps.append(step)
                if pinfo:
                    results.append({"act": kind, "ok": True,
                                    "msg": "带参数 " + ", ".join(pinfo.keys())})
                    continue
            elif kind in ("show", "hide"):
                wid = int(act.get("widget") or 0)
                row = db.one("SELECT id, screen_id, title FROM widgets WHERE id=?", (wid,))
                if not row or int(row["screen_id"]) != int(widget["screen_id"]):
                    return {"ok": False, "steps": steps, "results": results,
                            "error": f"{label}：组件不在当前屏内"}
                steps.append({"act": kind, "widget": wid})
            elif kind == "open_url":
                url = str(act.get("url") or "").strip()
                if not url.lower().startswith(("http://", "https://", "/")):
                    return {"ok": False, "steps": steps, "results": results,
                            "error": f"{label}：链接必须以 http(s):// 或 / 开头"}
                steps.append({"act": "open_url", "url": url})
            elif kind == "sound":
                steps.append({"act": "sound", "kind": str(act.get("kind") or "beep"),
                              "text": str(act.get("text") or "")})
            elif kind == "toast":
                steps.append({"act": "toast", "text": str(act.get("text") or "")})
            results.append({"act": kind, "ok": True, "msg": "交给前端"})
        except PermissionError as exc:
            return {"ok": False, "steps": steps, "results": results, "error": f"{label}：{exc}"}
        except Exception as exc:            # noqa: BLE001
            return {"ok": False, "steps": steps, "results": results,
                    "error": f"{label}：{type(exc).__name__}: {exc}"}

    return {"ok": True, "steps": steps, "results": results, "dry_run": dry_run}


def describe_actions(actions: list[dict]) -> list[str]:
    """给后台/接口返回人类可读的动作摘要（调试用）。"""
    out = []
    for a in normalize_actions(actions):
        kind = a["act"]
        if kind in WRITE_ACTS:
            row = _tag_row(a.get("tag")) or {}
            out.append(f"{kind} {row.get('name') or a.get('tag')} = {a.get('value', 1)}")
        elif kind == "nav":
            row = db.one("SELECT name FROM screens WHERE id=?", (a.get("screen"),)) or {}
            out.append(f"切换到「{row.get('name') or a.get('screen')}」")
        elif kind in ("show", "hide"):
            row = db.one("SELECT title FROM widgets WHERE id=?", (a.get("widget"),)) or {}
            out.append(f"{'显示' if kind == 'show' else '隐藏'}「{row.get('title') or a.get('widget')}」")
        else:
            out.append(kind)
    return out
