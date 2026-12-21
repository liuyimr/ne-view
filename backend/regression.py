"""NE-View 关键业务回归：独立临时数据库 + 真实 HTTP 服务，只依赖便携运行时。

    runtime\\python.exe backend\\regression.py

不读写项目 data 目录；结束后自动停止服务并删除临时库。
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

CHECKS = 0


def ok(label: str) -> None:
    global CHECKS
    CHECKS += 1
    print(f"[{CHECKS:02d}] PASS {label}", flush=True)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ne_view_regression_") as tmp:
        data_dir = Path(tmp) / "data"
        log_path = Path(tmp) / "server.log"
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env.update({"NED_DATA_DIR": str(data_dir), "NED_PORT": str(port),
                    "NED_HOST": "127.0.0.1", "PYTHONUTF8": "1"})
        log = log_path.open("w", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(HERE), env=env, stdout=log, stderr=subprocess.STDOUT,
        )

        def request(method: str, path: str, body=None, token: str = ""):
            payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers = {"Accept": "application/json"}
            if payload is not None:
                headers["Content-Type"] = "application/json"
            if token:
                headers["Authorization"] = "Bearer " + token
            req = urllib.request.Request(base + path, data=payload, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    status = response.status
                    raw = response.read()
                    content_type = response.headers.get("Content-Type", "")
            except urllib.error.HTTPError as exc:
                status = exc.code
                raw = exc.read()
                content_type = exc.headers.get("Content-Type", "")
            if "json" in content_type:
                return status, json.loads(raw.decode("utf-8"))
            return status, raw

        def expect(method: str, path: str, body=None, token: str = "", status: int = 200):
            code, data = request(method, path, body, token)
            if code != status:
                raise AssertionError(f"{method} {path}: expected {status}, got {code}: {data}")
            return data

        try:
            deadline = time.time() + 20
            while True:
                if proc.poll() is not None:
                    raise RuntimeError("测试服务提前退出")
                try:
                    code, health = request("GET", "/health")
                    if code == 200 and health.get("ok"):
                        break
                except (OSError, ValueError):
                    pass
                if time.time() > deadline:
                    raise TimeoutError("测试服务启动超时")
                time.sleep(0.2)
            ok("独立服务与全新种子库启动")

            login = expect("POST", "/api/login", {"username": "admin", "password": "admin123"})
            admin = login["token"]
            assert login["default_password"] is True
            me = expect("GET", "/api/me", token=admin)
            assert me["role"] == "admin"
            users = expect("GET", "/api/users", token=admin)["users"]
            assert users[0]["last_login"], "登录后必须写入 last_login"
            ok("登录、用户信息与最近登录时间")

            created = expect("POST", "/api/users", {
                "username": "reviewer", "password": "review123", "role": "operator"}, admin)["id"]
            reviewer = expect("POST", "/api/login", {"username": "reviewer", "password": "review123"})["token"]
            for path in ("/api/oplogs", "/api/oplogs/export.csv", "/api/notify/config", "/api/notify/log"):
                expect("GET", path, token=reviewer, status=403)
            assert expect("GET", "/api/screen?screen_id=1", token=reviewer)["id"] == 1
            expect("DELETE", f"/api/users/{created}", token=admin)
            expect("GET", "/api/me", token=reviewer, status=401)
            ok("操作员接口边界与删除账号即时撤销")

            role_id = expect("POST", "/api/users", {
                "username": "roleuser", "password": "role123", "role": "operator"}, admin)["id"]
            role_token = expect("POST", "/api/login", {"username": "roleuser", "password": "role123"})["token"]
            expect("PUT", f"/api/users/{role_id}", {"role": "engineer"}, admin)
            expect("GET", "/api/me", token=role_token, status=401)
            changed = expect("POST", "/api/login", {"username": "roleuser", "password": "role123"})
            assert changed["role"] == "engineer"
            expect("PUT", f"/api/users/{role_id}", {"password": "newrole123"}, admin)
            expect("GET", "/api/me", token=changed["token"], status=401)
            expect("POST", "/api/login", {"username": "roleuser", "password": "newrole123"})
            ok("改角色与管理员重置密码均撤销旧令牌")

            self_id = expect("POST", "/api/users", {
                "username": "selfuser", "password": "self123", "role": "operator"}, admin)["id"]
            self_token = expect("POST", "/api/login", {"username": "selfuser", "password": "self123"})["token"]
            result = expect("POST", "/api/password", {"old_password": "self123", "new_password": "self456"}, self_token)
            assert result["relogin"] is True
            expect("GET", "/api/me", token=self_token, status=401)
            expect("POST", "/api/login", {"username": "selfuser", "password": "self456"})
            assert self_id > 0
            ok("本人修改密码后要求重新登录")

            devices = expect("GET", "/api/devices", token=admin)["devices"]
            sim = next(d for d in devices if d["driver"] == "simulator")
            tags = expect("GET", "/api/tags", token=admin)["tags"]
            source = next(t for t in tags if t["device_id"] == sim["id"] and t["data_type"] != "bool")
            calc_name = "回归计算点"
            valid = expect("POST", "/api/tags/validate", {"expr": f'tag("{source["name"]}") * 2'}, admin)
            assert valid["ok"] is True
            invalid = expect("POST", "/api/tags/validate", {"expr": 'param("line", "默认")'}, admin)
            assert invalid["ok"] is False and "param" in invalid["error"]
            expect("POST", "/api/tags", {"name": "非法参数计算点", "kind": "virtual",
                                         "expr": 'param("line")', "device_id": 0}, admin, status=400)
            calc_id = expect("POST", "/api/tags", {"name": calc_name, "kind": "virtual",
                                                   "expr": f'tag("{source["name"]}") * 2',
                                                   "device_id": 0, "record": True}, admin)["id"]
            ok("计算点引用校验与 param() 全局禁用")

            bad_tag = {"name": "错误模拟地址", "device_id": sim["id"], "kind": "device", "address": "40001"}
            expect("POST", "/api/tags", bad_tag, admin, status=400)
            batch = expect("POST", "/api/tags/batch", {"device_id": sim["id"], "text": "错误点位,40001"}, admin)
            assert batch["created"] == 0 and batch["errors"]
            templated = expect("POST", "/api/tag-templates/modbus-meter/apply", {
                "device_id": sim["id"], "new_device_name": "", "name_prefix": "",
                "address_from": "", "address_to": ""}, admin)
            assert templated["created"] == 0 and templated["errors"]
            ok("新建、批量与模板入口均拦截错误模拟地址")

            writable = next((t for t in tags if t["device_id"] == sim["id"] and t["writable"]
                             and t["data_type"] != "bool"), None)
            if not writable:
                body = dict(source)
                body["writable"] = True
                expect("PUT", f"/api/tags/{source['id']}", body, admin)
                writable = dict(source, writable=True)
            first = expect("POST", f"/api/tags/{writable['id']}/write", {"value": 123.45}, admin)
            second = expect("POST", f"/api/tags/{writable['id']}/write", {"value": 123.45}, admin)
            assert abs(float(first["readback"]) - 123.45) < 1e-6, (writable, first, second)
            assert abs(float(second["readback"]) - 123.45) < 1e-6, (writable, first, second)
            ok("写入与相同目标值重复写入均返回正确回读")

            templates = expect("GET", "/api/templates", token=admin)["templates"]
            preview = expect("POST", "/api/wizard/preview", {
                "template_id": templates[0]["id"], "device_ids": [sim["id"]]}, admin)
            stats = preview["stats"]
            assert stats["widgets"] == stats["auto"] + stats["manual"] + stats["no_binding"]
            assert stats["missing"] == stats["auto"] - stats["auto_bound"]
            ok("向导区分自动绑定、待手绑与无需绑点")

            second_screen = expect("POST", "/api/screens", {
                "name": "回归第二屏", "title": "回归第二屏", "subtitle": "MIGRATION",
                "options": {"rotate": 0}, "sort": 2, "allowed_roles": ""}, admin)["id"]
            target_widget = expect("POST", "/api/widgets", {
                "screen_id": second_screen, "type": "text", "title": "回归目标组件",
                "subtitle": "", "tags": [], "options": {}, "x": 0, "y": 0, "w": 1, "h": 1,
                "px_x": 20, "px_y": 100, "px_w": 240, "px_h": 100}, admin)["id"]
            script_id = expect("POST", "/api/scripts", {
                "name": "回归脚本", "description": "", "trigger": "tag", "interval_sec": 60,
                "tag_id": source["id"], "edge": "any", "code": 'log("回归日志")',
                "enabled": True, "sort": 0}, admin)["id"]
            faceplate = expect("POST", "/api/widgets", {
                "screen_id": second_screen, "type": "faceplate", "title": "回归设备面板",
                "subtitle": "", "tags": [source["id"]],
                "options": {"slots": {"run": str(source["id"])}, "events": {"click": [
                    {"act": "nav", "screen": 1},
                    {"act": "show", "widget": target_widget},
                    {"act": "script", "id": script_id},
                    {"act": "write", "tag": source["id"], "value": 1},
                ]}}, "x": 0, "y": 0, "w": 1, "h": 1,
                "px_x": 300, "px_y": 100, "px_w": 480, "px_h": 240}, admin)["id"]
            template_id = expect("POST", "/api/tag-templates", {
                "name": "回归自定义模板", "kind": "tags", "device_id": sim["id"],
                "note": "迁移验证", "tag_ids": [source["id"]]}, admin)["id"]
            expect("PUT", "/api/settings", {"values": {"site_title": "回归迁移标题"}}, admin)
            backup = expect("GET", "/api/backup", token=admin)
            assert backup["version"] == 2 and len(backup["screens"]) >= 2
            assert any(t["id"] == calc_id and t["device_id"] == 0 for t in backup["tags"])
            assert any(s["id"] == script_id for s in backup["scripts"])
            assert any(t["id"] == template_id for t in backup["tag_templates"])
            assert backup["settings"]["site_title"] == "回归迁移标题"
            ok("完整备份包含全部屏、计算点、脚本、自定义模板和设置")

            expect("DELETE", f"/api/screens/{second_screen}", token=admin)
            expect("DELETE", f"/api/tags/{calc_id}", token=admin)
            expect("DELETE", f"/api/scripts/{script_id}", token=admin)
            expect("DELETE", f"/api/tag-templates/{template_id}", token=admin)
            before_restore = expect("GET", "/api/monitor/bootstrap?screen_id=1", token=admin)
            restored = expect("POST", "/api/restore", backup, admin)
            counts = restored["counts"]
            assert counts["screens"] == len(backup["screens"])
            assert counts["tags"] == len(backup["tags"])
            assert counts["widgets"] == len(backup["widgets"])
            assert counts["scripts"] == len(backup["scripts"])
            assert counts["tag_templates"] == len(backup["tag_templates"])
            assert restored["layout_version"] > int(before_restore["layout_version"])
            assert (data_dir / "backups" / restored["pre_restore_backup"]).exists()
            ok("删除后完整恢复，并生成恢复前自动备份")

            screens_now = expect("GET", "/api/screens", token=admin)["screens"]
            second_now = next(s for s in screens_now if s["name"] == "回归第二屏")
            main_now = next(s for s in screens_now if s["id"] != second_now["id"])
            tags_now = expect("GET", "/api/tags", token=admin)["tags"]
            source_now = next(t for t in tags_now if t["name"] == source["name"] and t["device_id"] != 0)
            assert source_now["id"] != source["id"], "AUTOINCREMENT 应制造真实 ID 重映射场景"
            assert any(t["name"] == calc_name and t["device_id"] == 0 for t in tags_now)
            scripts_now = expect("GET", "/api/scripts", token=admin)["scripts"]
            script_now = next(s for s in scripts_now if s["name"] == "回归脚本")
            assert script_now["tag_id"] == source_now["id"]
            screen_data = expect("GET", f"/api/screen?screen_id={second_now['id']}", token=admin)
            target_now = next(w for w in screen_data["widgets"] if w["title"] == "回归目标组件")
            face_now = next(w for w in screen_data["widgets"] if w["title"] == "回归设备面板")
            assert face_now["options"]["slots"]["run"] == str(source_now["id"])
            actions = face_now["options"]["events"]["click"]
            assert actions[0]["screen"] == main_now["id"]
            assert actions[1]["widget"] == target_now["id"]
            assert actions[2]["id"] == script_now["id"]
            assert actions[3]["tag"] == source_now["id"]
            settings_now = expect("GET", "/api/settings", token=admin)
            assert settings_now["site_title"] == "回归迁移标题"
            assert faceplate != face_now["id"]
            ok("设备/点位/屏幕/组件/脚本引用全部按新 ID 重映射")

            run = expect("POST", f"/api/scripts/{script_now['id']}/run", {"apply": False}, admin)
            assert run["ok"] is True and "回归日志" in run["logs"]
            script_logs = expect("GET", "/api/oplogs?kind=script&limit=50", token=admin)
            assert any("回归日志" in (r.get("message") or "") for r in script_logs["rows"])
            ok("成功脚本日志可在操作日志中查询")

            before_bad = expect("GET", "/api/backup", token=admin)
            bad_backup = copy.deepcopy(backup)
            bad_backup["devices"].append({"id": 999999, "name": None, "driver": "simulator"})
            failure = expect("POST", "/api/restore", bad_backup, admin, status=400)
            assert "原配置未改动" in failure["detail"]
            after_bad = expect("GET", "/api/backup", token=admin)
            before_shape = [(s["id"], s["name"]) for s in before_bad["screens"]]
            after_shape = [(s["id"], s["name"]) for s in after_bad["screens"]]
            assert before_shape == after_shape
            assert [(t["id"], t["name"]) for t in before_bad["tags"]] == [
                (t["id"], t["name"]) for t in after_bad["tags"]]
            assert after_bad["settings"]["site_title"] == "回归迁移标题"
            ok("还原中途失败整体回滚，原配置与 ID 完全保留")

            legacy = copy.deepcopy(backup)
            legacy["version"] = 1
            legacy.pop("screens", None)
            legacy.pop("scripts", None)
            legacy.pop("tag_templates", None)
            legacy["screen"] = backup["screens"][0]
            main_id = backup["screens"][0]["id"]
            legacy["widgets"] = [w for w in backup["widgets"] if w["screen_id"] == main_id]
            expect("POST", "/api/restore", legacy, admin)
            legacy_now = expect("GET", "/api/backup", token=admin)
            assert len(legacy_now["screens"]) == 1
            ok("旧版 v1 备份仍可恢复")

            print(f"\n全部 {CHECKS} 组关键业务回归通过 ✅", flush=True)
        except Exception:
            print("\n--- 测试服务日志 ---", file=sys.stderr)
            try:
                log.flush()
                print(log_path.read_text(encoding="utf-8", errors="replace")[-12000:], file=sys.stderr)
            except OSError:
                pass
            raise
        finally:
            log.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


if __name__ == "__main__":
    main()
