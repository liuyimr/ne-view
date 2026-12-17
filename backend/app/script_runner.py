"""NE Script 受限执行器（子进程）。

父进程把「脚本代码 + 点位快照 + 触发信息」写进 job.json，用独立 Python 进程运行本文件，
超时直接 kill，绝不影响采集线程。脚本只能通过注入的 read/write/log 等函数与外界交互，
没有 import、没有文件、没有网络、没有属性穿透。

用法：python script_runner.py <job.json> <out.json>
"""
from __future__ import annotations

import ast
import json
import sys
import time
import traceback
from datetime import datetime

MAX_SOURCE = 20000
MAX_NODES = 4000

# 允许的语法节点：只有赋值、条件、循环、表达式，够写联锁与统计
_ALLOWED = {
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.If, ast.For, ast.While,
    ast.Break, ast.Continue, ast.Pass,
    ast.Name, ast.Load, ast.Store, ast.Constant,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Call, ast.keyword,
    ast.List, ast.Tuple, ast.Dict, ast.Subscript, ast.Slice, ast.IfExp,
    ast.JoinedStr, ast.FormattedValue,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.USub, ast.UAdd, ast.Not,
    ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
}

_FUNCS = {
    "read", "tag", "write", "log", "now", "timestamp", "online",
    "abs", "min", "max", "round", "int", "float", "str", "bool", "len",
    "sorted", "sum", "range", "enumerate", "list", "dict",
}

_SAFE_BUILTINS = {
    "abs": abs, "min": min, "max": max, "round": round, "int": int, "float": float,
    "str": str, "bool": bool, "len": len, "sorted": sorted, "sum": sum,
    "range": range, "enumerate": enumerate, "list": list, "dict": dict,
    "True": True, "False": False, "None": None,
}


class ScriptError(Exception):
    pass


def validate_code(code: str) -> tuple[bool, str]:
    """静态校验，返回 (是否通过, 错误说明)。保存与执行前都会调用。"""
    if not isinstance(code, str) or not code.strip():
        return False, "脚本内容为空"
    if len(code) > MAX_SOURCE:
        return False, f"脚本太长（上限 {MAX_SOURCE} 字符）"
    try:
        tree = ast.parse(code, filename="<script>", mode="exec")
    except SyntaxError as exc:
        return False, f"第 {exc.lineno} 行语法错误：{exc.msg}"
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        return False, "脚本太复杂（语法节点过多），请拆分"
    for node in nodes:
        if type(node) not in _ALLOWED:
            name = type(node).__name__
            hint = {
                "Import": "不允许 import",
                "ImportFrom": "不允许 import",
                "Attribute": "不允许访问对象属性（如 .append / .upper）",
                "Lambda": "不支持 lambda，请用普通循环",
                "FunctionDef": "不支持自定义函数",
                "ClassDef": "不支持 class",
                "With": "不支持 with",
                "Try": "不支持 try/except",
                "Global": "不支持 global",
                "Nonlocal": "不支持 nonlocal",
                "DictComp": "不支持字典推导式",
                "ListComp": "不支持列表推导式，请用 for 循环 append 到列表",
                "SetComp": "不支持集合推导式",
                "Set": "不支持集合",
                "Yield": "不支持 yield",
                "Await": "不支持 await",
                "NamedExpr": "不支持 := 海象运算符",
            }.get(name, f"不支持的语法：{name}")
            return False, f"第 {getattr(node, 'lineno', '?')} 行：{hint}"
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            return False, f"第 {node.lineno} 行：不允许使用 {node.id}"
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                return False, f"第 {node.lineno} 行：只能调用内置函数"
            if node.func.id not in _FUNCS:
                return False, f"第 {node.lineno} 行：未知函数 {node.func.id}()，可用：{', '.join(sorted(_FUNCS))}"
    return True, ""


class Sandbox:
    def __init__(self, job: dict) -> None:
        self.tags = job.get("tags") or []
        self.devices = job.get("devices") or []
        self.trigger = job.get("trigger") or {}
        self.max_writes = int((job.get("limits") or {}).get("writes", 50))
        self.max_logs = int((job.get("limits") or {}).get("logs", 200))
        self.by_id = {int(t["id"]): t for t in self.tags}
        self.writes: list[dict] = []
        self.logs: list[str] = []

    # ---------------------------------------------------------- 点位
    def _find(self, ref) -> dict:
        if isinstance(ref, bool):
            raise ScriptError("点位参数不能是布尔值")
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            tag = self.by_id.get(int(ref))
            if not tag:
                raise ScriptError(f"点位 id={ref} 不存在")
            return tag
        name = str(ref).strip()
        if "/" in name:
            dev, _, tag_name = name.partition("/")
            dev = dev.strip()
            # 设备名允许简写：写入「1# 装配线」，实际设备是「1# 装配线 · S7-1500」
            def dev_ok(full):
                full = str(full or "")
                return dev in (full, full.split("·")[0].strip()) or (len(dev) >= 2 and dev in full)
            hits = [t for t in self.tags if dev_ok(t.get("device")) and t.get("name") == tag_name.strip()]
        else:
            hits = [t for t in self.tags if t.get("name") == name]
        if not hits:
            raise ScriptError(f"点位「{name}」不存在（可写 设备名/点位名 区分重名）")
        if len(hits) > 1:
            where = "、".join(str(t.get("device")) for t in hits)
            raise ScriptError(f"点位「{name}」重名，请写成 设备名/点位名，候选设备：{where}")
        return hits[0]

    def read(self, ref, default=None):
        try:
            tag = self._find(ref)
        except ScriptError:
            if default is not None:
                return default
            raise
        v = tag.get("value")
        return default if v is None and default is not None else v

    def write(self, ref, value):
        tag = self._find(ref)
        if len(self.writes) >= self.max_writes:
            raise ScriptError(f"单次运行写值超过 {self.max_writes} 个，已阻止")
        if isinstance(value, (dict, list, tuple)):
            raise ScriptError("只能写数字、布尔或字符串")
        self.writes.append({"id": int(tag["id"]), "name": tag.get("name"), "value": value})
        return True

    def log(self, *args):
        if len(self.logs) < self.max_logs:
            self.logs.append(" ".join(str(a) for a in args))

    def online(self, ref) -> bool:
        name = str(ref).strip()
        if name.isdigit():
            tag = self.by_id.get(int(name))
            name = str(tag.get("device")) if tag else ""
        if not name:
            return False
        # 设备名常写作「1# 装配线 · S7-1500」，允许只写「1# 装配线」或包含片段
        for d in self.devices:
            full = str(d.get("name") or "")
            short = full.split("·")[0].strip()
            if name in (full, short) or (len(name) >= 2 and name in full):
                return bool(d.get("online"))
        return False

    def now(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def timestamp(self) -> float:
        return time.time()

    def namespace(self) -> dict:
        return {
            "__builtins__": dict(_SAFE_BUILTINS),
            "read": self.read, "tag": self.read,
            "write": self.write, "log": self.log,
            "online": self.online, "now": self.now, "timestamp": self.timestamp,
            "ctx": dict(self.trigger),
        }


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: script_runner.py job.json out.json", file=sys.stderr)
        return 2
    job_path, out_path = sys.argv[1], sys.argv[2]
    started = time.time()
    result = {"ok": False, "error": "", "logs": [], "writes": [], "duration_ms": 0}
    box = None
    try:
        with open(job_path, "r", encoding="utf-8") as fh:
            job = json.load(fh)
        code = job.get("code") or ""
        ok, err = validate_code(code)
        if not ok:
            result["error"] = err
        else:
            box = Sandbox(job)
            tree = ast.parse(code, filename="<script>", mode="exec")
            exec(compile(tree, "<script>", "exec"), box.namespace())  # noqa: S102 - 受限 AST
            result["ok"] = True
    except ScriptError as exc:
        result["error"] = str(exc)
    except Exception as exc:                # noqa: BLE001
        tb = traceback.format_exc(limit=3).strip().splitlines()
        tail = " | ".join(x.strip() for x in tb[-3:])
        result["error"] = f"{type(exc).__name__}: {exc}（{tail}）"
    finally:
        if box is not None:
            result["logs"] = box.logs
            result["writes"] = box.writes
        result["duration_ms"] = int((time.time() - started) * 1000)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())