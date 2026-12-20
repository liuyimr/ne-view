"""报警推送：企业微信 / 钉钉 / 邮件。

三条设计原则（现场最在意的点）：

1. **零依赖**：只用标准库 urllib / smtplib，不引 requests、不装 SDK，
   便携包大小和离线部署都不受影响。
2. **不刷屏**：同一渠道在 ``merge_sec`` 窗口内产生的多条报警合并成一条发出；
   阈值抖动、批量上线的报警不会一口气推 50 条。
3. **不漏关键**：报警产生后超过 ``escalate_min`` 分钟仍未确认，再推一次
   「仍未确认」提醒（每条报警只升一次）；可配置最低推送等级与免打扰时段。

webhook / SMTP 密码只在服务端保存与使用，前端只看到掩码。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import queue
import smtplib
import threading
import time
import urllib.parse
import urllib.request
from email.header import Header
from email.mime.text import MIMEText
from typing import Any

from . import db

LEVEL_CN = {"hihi": "高高限", "high": "高限", "low": "低限", "lolo": "低低限"}
LEVEL_RANK = {"lolo": 1, "low": 1, "high": 2, "hihi": 3}
RANK_NAME = {1: "低", 2: "高", 3: "紧急"}
CHANNELS = ("wecom", "dingtalk", "mail")
CHANNEL_CN = {"wecom": "企业微信", "dingtalk": "钉钉", "mail": "邮件"}

_DEFAULT: dict[str, Any] = {
    "enabled": False,
    "min_level": 1,                 # 1=低限及以上，2=只推高限，3=只推高高限
    "merge_sec": 60,                # 合并窗口（秒），0=不合并
    "escalate_on": True,
    "escalate_min": 15,             # 未确认多久再提醒
    "on_clear": False,              # 恢复时是否也推一条
    "quiet_on": False,
    "quiet_start": "22:00",
    "quiet_end": "07:00",
    "wecom": {"on": False, "webhook": ""},
    "dingtalk": {"on": False, "webhook": "", "secret": ""},
    "mail": {"on": False, "host": "", "port": 465, "ssl": True, "user": "",
             "password": "", "to": "", "subject": "NE-View 报警"},
}

_q: "queue.Queue[dict]" = queue.Queue(maxsize=1000)
_lock = threading.Lock()
_started = False
_escalated: set[int] = set()


# ------------------------------------------------------------------ 配置
def _merge(base: dict, patch: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    raw = db.get_setting("notify_config", "")
    cfg = json.loads(json.dumps(_DEFAULT))
    if raw:
        try:
            cfg = _merge(cfg, json.loads(raw))
        except json.JSONDecodeError:
            pass
    return cfg


def save_config(patch: dict) -> dict:
    cfg = _merge(load_config(), patch or {})
    cfg["min_level"] = max(1, min(3, int(cfg.get("min_level") or 1)))
    cfg["merge_sec"] = max(0, min(3600, int(cfg.get("merge_sec") if cfg.get("merge_sec") is not None else 60)))
    cfg["escalate_min"] = max(0, min(1440, int(cfg.get("escalate_min") if cfg.get("escalate_min") is not None else 15)))
    for ch in CHANNELS:
        cfg.setdefault(ch, {})
    db.set_setting("notify_config", json.dumps(cfg, ensure_ascii=False))
    return cfg


def mask_config(cfg: dict) -> dict:
    """给前端看的配置：密码只回长度提示，不回明文。"""
    out = json.loads(json.dumps(cfg))
    mail = out.get("mail") or {}
    if mail.get("password"):
        mail["password"] = "******"
        mail["has_password"] = True
    for ch in ("wecom", "dingtalk"):
        hook = (out.get(ch) or {}).get("webhook") or ""
        if hook:
            out[ch]["webhook_shown"] = hook[:38] + ("…" if len(hook) > 38 else "")
    return out


def apply_secret(cfg: dict, body: dict) -> dict:
    """前端把密码留空/回传 * 时保留库里的旧值。"""
    body = json.loads(json.dumps(body or {}))
    mail = body.get("mail") or {}
    if "password" in mail and (mail["password"] in ("", "******") or str(mail["password"]).startswith("*")):
        mail.pop("password", None)
    body["mail"] = mail
    return _merge(cfg, body)


# ------------------------------------------------------------------ 免打扰
def _in_quiet(cfg: dict, now: time.struct_time | None = None) -> bool:
    if not cfg.get("quiet_on"):
        return False
    t = now or time.localtime()
    cur = t.tm_hour * 60 + t.tm_min
    try:
        sh, sm = [int(x) for x in str(cfg.get("quiet_start") or "22:00").split(":")]
        eh, em = [int(x) for x in str(cfg.get("quiet_end") or "07:00").split(":")]
    except ValueError:
        return False
    start, end = sh * 60 + sm, eh * 60 + em
    if start == end:
        return False
    return start <= cur < end if start < end else (cur >= start or cur < end)


# ------------------------------------------------------------------ 发送
def _post_json(url: str, payload: dict, timeout: int = 8) -> tuple[bool, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("utf-8", "replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return True, text[:200]
    code = data.get("errcode", data.get("code", 0))
    if code in (0, None):
        return True, "ok"
    return False, f"{code}: {data.get('errmsg') or text[:160]}"


def _dingtalk_url(cfg: dict) -> str:
    hook = str((cfg.get("dingtalk") or {}).get("webhook") or "").strip()
    secret = str((cfg.get("dingtalk") or {}).get("secret") or "").strip()
    if not secret:
        return hook
    ts = str(int(time.time() * 1000))
    sign_raw = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), sign_raw, hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest))
    sep = "&" if "?" in hook else "?"
    return f"{hook}{sep}timestamp={ts}&sign={sign}"


def _send_mail(cfg: dict, title: str, text: str) -> tuple[bool, str]:
    m = cfg.get("mail") or {}
    host = str(m.get("host") or "").strip()
    to = [x.strip() for x in str(m.get("to") or "").replace(";", ",").split(",") if x.strip()]
    if not host or not to:
        return False, "邮件服务器或收件人为空"
    from_addr = str(m.get("user") or "").strip() or to[0]
    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = Header(title, "utf-8")
    msg["From"] = from_addr
    msg["To"] = ", ".join(to)
    port = int(m.get("port") or (465 if m.get("ssl", True) else 25))
    try:
        if m.get("ssl", True):
            srv = smtplib.SMTP_SSL(host, port, timeout=12)
        else:
            srv = smtplib.SMTP(host, port, timeout=12)
            try:
                srv.starttls()
            except smtplib.SMTPException:
                pass
        try:
            if m.get("user"):
                srv.login(str(m.get("user")), str(m.get("password") or ""))
            srv.sendmail(from_addr, to, msg.as_string())
        finally:
            try:
                srv.quit()
            except Exception:            # noqa: BLE001
                pass
        return True, f"已发送给 {len(to)} 人"
    except Exception as exc:             # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def send(channel: str, title: str, text: str) -> tuple[bool, str]:
    """按渠道发送一条消息，返回 (ok, 说明)。"""
    cfg = load_config()
    try:
        if channel == "wecom":
            hook = str((cfg.get("wecom") or {}).get("webhook") or "").strip()
            if not hook:
                return False, "未配置企业微信 webhook"
            return _post_json(hook, {"msgtype": "markdown",
                                     "markdown": {"content": text}})
        if channel == "dingtalk":
            hook = str((cfg.get("dingtalk") or {}).get("webhook") or "").strip()
            if not hook:
                return False, "未配置钉钉 webhook"
            return _post_json(_dingtalk_url(cfg), {"msgtype": "markdown",
                                                  "markdown": {"title": title, "text": text}})
        if channel == "mail":
            return _send_mail(cfg, title, text)
        return False, "未知渠道"
    except Exception as exc:             # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def log(channel: str, ok: bool, title: str, detail: str = "") -> None:
    try:
        db.execute("INSERT INTO notify_log(ts, channel, ok, title, detail) VALUES(?,?,?,?,?)",
                   (int(time.time()), channel, 1 if ok else 0, title[:200], (detail or "")[:500]))
        db.execute("DELETE FROM notify_log WHERE id NOT IN "
                   "(SELECT id FROM notify_log ORDER BY id DESC LIMIT 2000)")
    except Exception:                    # noqa: BLE001
        pass


def active_channels(cfg: dict | None = None) -> list[str]:
    cfg = cfg or load_config()
    if not cfg.get("enabled"):
        return []
    return [ch for ch in CHANNELS if (cfg.get(ch) or {}).get("on")]


# ------------------------------------------------------------------ 消息体
def _fmt_time(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError):
        return time.strftime("%Y-%m-%d %H:%M:%S")


def _one_line(item: dict) -> str:
    dev = item.get("device_name") or ""
    tag = item.get("tag_name") or ""
    name = f"{dev} · {tag}" if dev and tag else (tag or "点位")
    lvl = LEVEL_CN.get(item.get("level") or "", item.get("level") or "")
    val = item.get("value")
    unit = item.get("unit") or ""
    vs = "" if val is None else f"{val:g}{unit}"
    return f"- **{name}** {lvl}：{vs}"


def build_batch(items: list[dict], kind: str = "alarm") -> tuple[str, str]:
    """把若干报警拼成一条 markdown。返回 (标题, 正文)。"""
    if kind == "clear":
        head = f"✅ NE-View 报警恢复（{len(items)} 条）"
    elif kind == "escalate":
        head = f"⏰ NE-View 报警未确认（{len(items)} 条）"
    else:
        head = f"🚨 NE-View 报警（{len(items)} 条）" if len(items) > 1 else "🚨 NE-View 报警"
    lines = [f"### {head}"]
    for it in items[:20]:
        lines.append(_one_line(it))
        lines.append(f"  <font color=\"comment\">{_fmt_time(it.get('ts'))}</font>")
    if len(items) > 20:
        lines.append(f"- …… 另有 {len(items) - 20} 条，请登录后台查看")
    if kind == "escalate":
        lines.append("\n> 以上报警超过设定时间仍未确认，请尽快处理。")
    lines.append(f"\n> 时间：{_fmt_time(time.time())}")
    return head, "\n".join(lines)


def _mail_body(item_list: list[dict], kind: str) -> str:
    rows = []
    for it in item_list[:50]:
        dev = it.get("device_name") or ""
        tag = it.get("tag_name") or ""
        name = f"{dev} · {tag}" if dev and tag else (tag or "点位")
        lvl = LEVEL_CN.get(it.get("level") or "", it.get("level") or "")
        val = it.get("value")
        unit = it.get("unit") or ""
        vs = "" if val is None else f"{val:g}{unit}"
        rows.append(f"<tr><td>{html.escape(name)}</td><td>{html.escape(lvl)}</td>"
                    f"<td>{html.escape(vs)}</td><td>{_fmt_time(it.get('ts'))}</td></tr>")
    title = {"clear": "报警恢复", "escalate": "报警未确认"}.get(kind, "报警")
    return (f"<h3>NE-View {title}（{len(item_list)} 条）</h3>"
            "<table border=1 cellspacing=0 cellpadding=6 style=\"border-collapse:collapse;font-size:13px\">"
            "<tr><th>点位</th><th>级别</th><th>值</th><th>时间</th></tr>"
            + "".join(rows) + "</table>")


# ------------------------------------------------------------------ 队列
def on_alarm(item: dict) -> None:
    """报警产生时调用（engine 内部），只入队，绝不阻塞采集线程。"""
    try:
        cfg = load_config()
        if not cfg.get("enabled"):
            return
        if int(LEVEL_RANK.get(item.get("level") or "", 1)) < int(cfg.get("min_level") or 1):
            return
        if _in_quiet(cfg):
            return
        _q.put_nowait({"kind": "alarm", "item": item, "ts": time.time()})
    except Exception:                    # noqa: BLE001
        pass


def on_clear(item: dict) -> None:
    try:
        cfg = load_config()
        if not (cfg.get("enabled") and cfg.get("on_clear")):
            return
        if _in_quiet(cfg):
            return
        _q.put_nowait({"kind": "clear", "item": item, "ts": time.time()})
    except Exception:                    # noqa: BLE001
        pass


def _dispatch(kind: str, items: list[dict]) -> None:
    cfg = load_config()
    chans = active_channels(cfg)
    if not chans or not items:
        return
    title, text = build_batch(items, kind)
    for ch in chans:
        if ch == "mail":
            ok, detail = _send_mail(cfg, title.replace("**", ""), _mail_body(items, kind))
        else:
            ok, detail = send(ch, title, text)
        log(ch, ok, title, detail)


def _worker() -> None:
    pending: list[dict] = []
    kind = "alarm"
    due = 0.0
    while True:
        timeout = 1.0
        if pending:
            timeout = max(0.05, min(1.0, due - time.time()))
        try:
            ev = _q.get(timeout=timeout)
        except queue.Empty:
            ev = None
        if ev:
            cfg = load_config()
            merge = int(cfg.get("merge_sec") or 0)
            if not pending:
                due = time.time() + merge
                kind = ev["kind"]
            elif ev["kind"] != kind:     # 恢复消息不和新报警混在一起
                _dispatch(kind, pending)
                pending, kind = [], ev["kind"]
                due = time.time() + merge
            pending.append(ev["item"])
            if merge <= 0:
                _dispatch(kind, pending)
                pending = []
        if pending and time.time() >= due:
            _dispatch(kind, pending)
            pending = []
        _scan_escalation()


def _scan_escalation() -> None:
    """未确认报警升级：每条报警只升一次。"""
    global _escalated
    cfg = load_config()
    if not (cfg.get("enabled") and cfg.get("escalate_on")):
        return
    mins = int(cfg.get("escalate_min") or 0)
    if mins <= 0:
        return
    if _in_quiet(cfg):
        return
    try:
        from . import engine
        alarms = engine.runtime.snapshot().get("alarms") or {}
    except Exception:                    # noqa: BLE001
        return
    now = time.time()
    ready: list[dict] = []
    alive: set[int] = set()
    for a in alarms.values():
        if a.get("ack"):
            continue
        alive.add(int(a.get("id") or 0))
        aid = int(a.get("id") or 0)
        if aid in _escalated:
            continue
        if now - float(a.get("ts") or 0) >= mins * 60:
            tag = db.one("SELECT t.name AS tag_name, t.unit AS unit, d.name AS device_name "
                         "FROM tags t LEFT JOIN devices d ON d.id=t.device_id WHERE t.id=?",
                         (a.get("tag_id"),)) or {}
            ready.append({**a, **tag})
            _escalated.add(aid)
    _escalated &= alive | set(list(_escalated)[-200:])
    if ready:
        _dispatch("escalate", ready)


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    t = threading.Thread(target=_worker, name="ne-notify", daemon=True)
    t.start()


def test_channel(channel: str) -> tuple[bool, str]:
    """发一条测试消息，用于现场联调。"""
    cfg = load_config()
    item = {"level": "high", "tag_name": "测试点位", "device_name": "NE-View 自检",
            "value": 42.0, "unit": "", "ts": time.time()}
    title, text = build_batch([item])
    if channel == "mail":
        return _send_mail(cfg, "NE-View 报警推送测试", _mail_body([item], "alarm"))
    return send(channel, title, text)
