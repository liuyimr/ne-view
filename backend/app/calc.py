"""计算点位：后端表达式求值，语法与前端 web/js/expr.js 完全一致。

为什么不用 eval：表达式来自现场配置，必须能被审计、能被限制。
这里先分词，再用递归下降构造 AST，最后按白名单求值，
任何赋值、属性访问、未知函数都进不来。

语法：数字 / 字符串 / true / false / null、tag("设备.点位")、online("设备")、
      now()、timestamp()、param("名称")、abs / min / max / round / int / float / len、
      + - * / %、比较、&& || !、三元 ?:。
"""
from __future__ import annotations

import math
import re
import time
from typing import Any

FUNCS = ("tag", "read", "online", "now", "timestamp", "param",
         "abs", "min", "max", "round", "int", "float", "len")
KEYWORDS = {"true": True, "false": False, "null": None}
MAX_LEN = 500

_NUM_RE = re.compile(r"[0-9.]+")
_ID_RE = re.compile(r"[A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5]*")
_TWO = ("==", "!=", ">=", "<=", "&&", "||")
_ONE = "+-*/%<>!?:(),"


class ExprError(ValueError):
    def __init__(self, msg: str, pos: int | None = None):
        super().__init__(f"第 {pos + 1} 个字符：{msg}" if pos is not None else msg)
        self.pos = pos


# ------------------------------------------------------------------ 词法
def tokenize(src: str) -> list[dict]:
    out: list[dict] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            m = _NUM_RE.match(src, i)
            raw = m.group(0) if m else ch
            try:
                out.append({"k": "num", "v": float(raw), "p": i})
            except ValueError:
                raise ExprError("数字写错了：" + raw, i) from None
            i += len(raw)
            continue
        if ch in ("'", '"'):
            j, buf = i + 1, []
            while j < n and src[j] != ch:
                if src[j] == "\\" and j + 1 < n:
                    buf.append(src[j + 1])
                    j += 2
                    continue
                buf.append(src[j])
                j += 1
            if j >= n:
                raise ExprError("字符串少了收尾引号", i)
            out.append({"k": "str", "v": "".join(buf), "p": i})
            i = j + 1
            continue
        if _ID_RE.match(src, i):
            m = _ID_RE.match(src, i)
            out.append({"k": "id", "v": m.group(0), "p": i})
            i = m.end()
            continue
        two = src[i:i + 2]
        if two in _TWO:
            out.append({"k": "op", "v": two, "p": i})
            i += 2
            continue
        if ch in _ONE:
            out.append({"k": "op", "v": ch, "p": i})
            i += 1
            continue
        raise ExprError("不认识的字符：" + ch, i)
    out.append({"k": "end", "v": "", "p": n})
    return out


# ------------------------------------------------------------------ 语法
class _Parser:
    def __init__(self, tokens: list[dict]):
        self.ts = tokens
        self.p = 0

    def peek(self) -> dict:
        return self.ts[self.p]

    def is_op(self, v: str) -> bool:
        t = self.ts[self.p]
        return t["k"] == "op" and t["v"] == v

    def eat(self, v: str) -> None:
        t = self.ts[self.p]
        if t["k"] != "op" or t["v"] != v:
            raise ExprError("这里应该是 " + v, t["p"])
        self.p += 1

    def primary(self) -> dict:
        t = self.peek()
        if t["k"] == "num":
            self.p += 1
            return {"t": "num", "v": t["v"]}
        if t["k"] == "str":
            self.p += 1
            return {"t": "str", "v": t["v"]}
        if t["k"] == "id":
            name, pos = t["v"], t["p"]
            self.p += 1
            if self.is_op("("):
                self.p += 1
                args: list[dict] = []
                if not self.is_op(")"):
                    args.append(self.expr())
                    while self.is_op(","):
                        self.p += 1
                        args.append(self.expr())
                self.eat(")")
                if name not in FUNCS:
                    raise ExprError("不支持的函数 " + name + "()，可用：" + " / ".join(FUNCS), pos)
                return {"t": "call", "name": name, "args": args}
            if name in KEYWORDS:
                return {"t": "lit", "v": KEYWORDS[name]}
            raise ExprError("未知标识符 " + name + "，点位请写成 tag(\"点位名\")", pos)
        if t["k"] == "op" and t["v"] == "(":
            self.p += 1
            node = self.expr()
            self.eat(")")
            return node
        raise ExprError("这里缺少数字、字符串或 tag(...)", t["p"])

    def unary(self) -> dict:
        t = self.peek()
        if t["k"] == "op" and t["v"] in ("!", "-", "+"):
            self.p += 1
            return {"t": "un", "op": t["v"], "a": self.unary()}
        return self.primary()

    def mul(self) -> dict:
        node = self.unary()
        while self.peek()["k"] == "op" and self.peek()["v"] in ("*", "/", "%"):
            op = self.peek()["v"]
            self.p += 1
            node = {"t": "bin", "op": op, "a": node, "b": self.unary()}
        return node

    def add(self) -> dict:
        node = self.mul()
        while self.peek()["k"] == "op" and self.peek()["v"] in ("+", "-"):
            op = self.peek()["v"]
            self.p += 1
            node = {"t": "bin", "op": op, "a": node, "b": self.mul()}
        return node

    def cmp(self) -> dict:
        node = self.add()
        while self.peek()["k"] == "op" and self.peek()["v"] in ("<", "<=", ">", ">=", "==", "!="):
            op = self.peek()["v"]
            self.p += 1
            node = {"t": "bin", "op": op, "a": node, "b": self.add()}
        return node

    def and_(self) -> dict:
        node = self.cmp()
        while self.is_op("&&"):
            self.p += 1
            node = {"t": "bin", "op": "&&", "a": node, "b": self.cmp()}
        return node

    def or_(self) -> dict:
        node = self.and_()
        while self.is_op("||"):
            self.p += 1
            node = {"t": "bin", "op": "||", "a": node, "b": self.and_()}
        return node

    def expr(self) -> dict:
        cond = self.or_()
        if self.is_op("?"):
            self.p += 1
            a = self.expr()
            self.eat(":")
            b = self.expr()
            return {"t": "cond", "c": cond, "a": a, "b": b}
        return cond


def parse(src: Any) -> dict:
    text = str(src or "")
    if not text.strip():
        raise ExprError("表达式为空", 0)
    if len(text) > MAX_LEN:
        raise ExprError(f"表达式太长（上限 {MAX_LEN} 字符）", 0)
    p = _Parser(tokenize(text))
    node = p.expr()
    if p.peek()["k"] != "end":
        raise ExprError("有多余的内容", p.peek()["p"])
    return node


_CACHE: dict[str, dict] = {}


def compile_expr(src: Any) -> dict:
    key = str(src or "")
    if key in _CACHE:
        return _CACHE[key]
    node = parse(key)
    if len(_CACHE) > 300:
        _CACHE.clear()
    _CACHE[key] = node
    return node


# ------------------------------------------------------------------ 引用收集
def collect_refs(node: dict, tags: list[str], devices: list[str], params: list[str]) -> None:
    if not isinstance(node, dict):
        return
    if node.get("t") == "call":
        name = node.get("name")
        args = node.get("args") or []
        first = args[0] if args else None
        if first and first.get("t") in ("str", "num"):
            val = str(first.get("v"))
            if name in ("tag", "read"):
                tags.append(val)
            elif name == "online":
                devices.append(val)
            elif name == "param":
                params.append(val)
    for k in ("a", "b", "c"):
        if isinstance(node.get(k), dict):
            collect_refs(node[k], tags, devices, params)
    for x in node.get("args") or []:
        collect_refs(x, tags, devices, params)


def check(src: Any) -> dict:
    try:
        ast = compile_expr(src)
    except ExprError as exc:
        return {"ok": False, "error": str(exc), "refs": [], "online": [], "params": []}
    tags: list[str] = []
    devices: list[str] = []
    params: list[str] = []
    collect_refs(ast, tags, devices, params)
    dedup = lambda xs: list(dict.fromkeys(xs))       # noqa: E731
    if params:
        return {"ok": False,
                "error": "param() 是随大屏页面变化的参数，不能用于全局计算点位；请改用 tag() 引用固定点位",
                "refs": dedup(tags), "online": dedup(devices), "params": dedup(params)}
    return {"ok": True, "error": "", "refs": dedup(tags),
            "online": dedup(devices), "params": dedup(params)}


# ------------------------------------------------------------------ 求值
def _num(x: Any) -> float:
    if x is None:
        return 0.0
    if isinstance(x, bool):
        return 1.0 if x else 0.0
    if isinstance(x, (int, float)):
        return float(x)
    try:
        return float(str(x).strip())
    except (TypeError, ValueError):
        return float("nan")


def _trunc(x: Any) -> int:
    v = _num(x)
    if math.isnan(v) or math.isinf(v):
        return 0
    return int(v)


def _js_round(x: float) -> float:
    """JS Math.round：.5 向 +∞ 取整，负数 -2.5 → -2。"""
    if math.isnan(x) or math.isinf(x):
        return x
    return float(math.floor(x + 0.5))


def _text(x: Any) -> str:
    if x is None:
        return "null"
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _js_str(x: Any) -> str:
    """拼接时的字符串化：null 视作空串（与前端 expr.js 一致）。"""
    return "" if x is None else _text(x)


def _loose_eq(a: Any, b: Any) -> bool:
    a_str, b_str = isinstance(a, str), isinstance(b, str)
    if a_str == b_str:
        return a == b
    # 一边是字符串、一边是数字：JS 会把字符串转数字再比
    return _text(a) == _text(b) or _num(a) == _num(b)


def _compare(a: Any, b: Any, op: str) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        left, right = a, b
    else:
        left, right = _num(a), _num(b)
    if op == "<":
        return left < right
    if op == "<=":
        return left <= right
    if op == ">":
        return left > right
    return left >= right


def eval_node(node: dict, env: dict) -> Any:
    t = node.get("t")
    if t in ("num", "str", "lit"):
        return node.get("v")
    if t == "call":
        name = node["name"]
        args = [eval_node(a, env) for a in node.get("args") or []]
        if name in ("tag", "read"):
            fn = env.get("tag")
            return fn(args[0] if args else None) if fn else None
        if name == "online":
            fn = env.get("online")
            return bool(fn(args[0] if args else None)) if fn else False
        if name == "param":
            params = env.get("params") or {}
            return params.get(str(args[0])) if args else ""
        if name == "now":
            d = time.localtime()
            return time.strftime("%Y-%m-%d %H:%M:%S", d)
        if name == "timestamp":
            return int(time.time() * 1000)
        if name == "abs":
            return abs(_num(args[0] if args else 0))
        if name == "min":
            vals = [_num(a) for a in args] or [float("inf")]
            return min(vals)
        if name == "max":
            vals = [_num(a) for a in args] or [float("-inf")]
            return max(vals)
        if name == "round":
            digits = 0
            if len(args) > 1:
                digits = max(0, min(4, _trunc(args[1])))
            factor = 10.0 ** digits
            return _js_round(_num(args[0] if args else 0) * factor) / factor
        if name == "int":
            return _trunc(args[0] if args else 0)
        if name == "float":
            return _num(args[0] if args else 0)
        if name == "len":
            return len("" if args and args[0] is None else _text(args[0] if args else ""))
        raise ExprError("不支持的函数 " + str(name))
    if t == "un":
        v = eval_node(node["a"], env)
        if node["op"] == "!":
            return not v
        if node["op"] == "-":
            return -_num(v)
        return _num(v)
    if t == "cond":
        return eval_node(node["a"], env) if eval_node(node["c"], env) else eval_node(node["b"], env)
    if t == "bin":
        op = node["op"]
        a = eval_node(node["a"], env)
        if op == "&&":
            return eval_node(node["b"], env) if a else a
        if op == "||":
            return a if a else eval_node(node["b"], env)
        b = eval_node(node["b"], env)
        if op == "+":
            if isinstance(a, str) or isinstance(b, str):
                return _js_str(a) + _js_str(b)
            return _num(a) + _num(b)
        if op == "-":
            return _num(a) - _num(b)
        if op == "*":
            return _num(a) * _num(b)
        if op == "/":
            if _num(b) == 0:
                raise ExprError("除数为 0")
            return _num(a) / _num(b)
        if op == "%":
            if _num(b) == 0:
                raise ExprError("除数为 0")
            return math.fmod(_num(a), _num(b))
        if op in ("<", "<=", ">", ">="):
            return _compare(a, b, op)
        if op == "==":
            return _loose_eq(a, b)
        if op == "!=":
            return not _loose_eq(a, b)
        raise ExprError("未知运算符 " + str(op))
    raise ExprError("表达式节点不支持")


def run(src: Any, env: dict) -> Any:
    return eval_node(compile_expr(src), env or {})


def normalize_value(value: Any) -> Any:
    """求值结果落库前的归一化：bool → 1/0，NaN/Inf → None（前端显示「—」）。"""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, int):
        return float(value)
    return value


# ------------------------------------------------------------------ 依赖拓扑
def plan(rows: list[dict], tags_by_name: dict[str, list[int]],
         tags_by_device: dict[tuple[str, str], int]) -> dict:
    """给计算点位排执行顺序。

    rows: kind='virtual' 的点位行（需含 id/name/expr）
    tags_by_name: {点位名: [id, ...]}（含虚拟点，用于按名引用）
    tags_by_device: {(设备名, 点位名): id}

    返回 {"ordered": [...], "errors": {id: msg}, "deps": {id: [tag_id]}}
    """
    errors: dict[int, str] = {}
    deps: dict[int, list[int]] = {}
    by_id = {int(r["id"]): r for r in rows}

    for row in rows:
        tid = int(row["id"])
        info = check(row.get("expr"))
        if not info["ok"]:
            errors[tid] = info["error"]
            continue
        ids: list[int] = []
        missing: list[str] = []
        for ref in info["refs"]:
            found = resolve_ref(ref, tags_by_name, tags_by_device)
            if found is None:
                missing.append(ref)
            elif found in ids:
                continue
            else:
                ids.append(found)
        if missing:
            errors[tid] = "找不到点位：" + "、".join(missing)
            continue
        deps[tid] = ids
        row["_deps"] = ids

    # Kahn 拓扑：虚拟点之间允许互相引用，出现环就判错
    ordered: list[int] = []
    pending = {tid: [d for d in ids if d in by_id] for tid, ids in deps.items()}
    ready = [tid for tid in pending if not pending[tid]]
    done: set[int] = set()
    while ready:
        tid = ready.pop(0)
        ordered.append(tid)
        done.add(tid)
        for other, deps_list in pending.items():
            if other in done or other not in pending:
                continue
            if tid in deps_list:
                deps_list.remove(tid)
                if not deps_list and other not in ordered:
                    ready.append(other)
    for tid in pending:
        if tid not in done and tid not in errors:
            errors[tid] = "计算点位之间存在循环引用，请检查表达式"

    return {
        "ordered": [by_id[tid] for tid in ordered],
        "errors": errors,
        "deps": {tid: deps.get(tid, []) for tid in deps},
    }


def resolve_ref(ref: str, tags_by_name: dict[str, list[int]],
                tags_by_device: dict[tuple[str, str], int]) -> int | None:
    """把表达式里的引用解析成点位 id。

    优先「设备名.点位名」精确匹配；否则按点位名全局匹配（必须唯一）。
    """
    text = str(ref or "")
    if "." in text:
        dev, _, name = text.rpartition(".")
        hit = tags_by_device.get((dev.strip(), name.strip()))
        if hit:
            return hit
    hits = tags_by_name.get(text) or tags_by_name.get(text.strip())
    if hits and len(hits) == 1:
        return hits[0]
    if hits and len(hits) > 1:
        return None                      # 重名，必须写全「设备名.点位名」
    if "." in text:
        dev, _, name = text.rpartition(".")
        hits = tags_by_name.get(name.strip())
        if hits and len(hits) == 1:
            return hits[0]
    return None
