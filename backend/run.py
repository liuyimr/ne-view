"""启动入口：python run.py

可直接双击「启动大屏.bat」，或命令行：
    python run.py            # 默认 0.0.0.0:8000，端口被占用时自动往后找一个
    python run.py 8080       # 指定端口
    set NE_NO_BROWSER=1      # 不自动打开浏览器（做服务/远程调试时用）
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import webbrowser

# 便携版 Python（runtime\python.exe）以 ._pth 隔离方式启动时不会把当前目录加入 sys.path，
# 这里显式补上，保证两种运行方式行为一致。
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import uvicorn

from app.config import HOST, PORT


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:                       # noqa: BLE001
        return "127.0.0.1"


def port_free(port: int) -> bool:
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_port(preferred: int) -> int:
    if port_free(preferred):
        return preferred
    for offset in range(1, 21):
        cand = preferred + offset
        if port_free(cand):
            print(f"  [提示] 端口 {preferred} 已被其它程序占用，改用 {cand}")
            return cand
    print(f"  [警告] {preferred}~{preferred + 20} 都被占用，请先关掉占用程序")
    return preferred


def main() -> None:
    preferred = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    port = pick_port(preferred)
    ip = local_ip()
    print("=" * 62)
    print("  NE 工业数据大屏  v1.2.0")
    print("=" * 62)
    print(f"  大屏地址   http://{ip}:{port}/")
    print(f"  可视化编辑 http://{ip}:{port}/editor")
    print(f"  配置后台   http://{ip}:{port}/admin")
    print(f"  本机访问   http://127.0.0.1:{port}/")
    print(f"  默认账号   admin / admin123（登录后请及时修改）")
    print("=" * 62)

    if not os.environ.get("NE_NO_BROWSER"):
        url = f"http://127.0.0.1:{port}/"
        threading.Timer(2.5, lambda: webbrowser.open(url)).start()

    uvicorn.run("app.main:app", host=HOST, port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()